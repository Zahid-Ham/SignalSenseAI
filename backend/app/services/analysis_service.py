"""Application service orchestrating bounded waste analyses and SQLite persistence."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Any

import anyio
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.exceptions import ConflictError, InvalidQueryError, NotFoundError
from app.intelligence.waste_detection.thresholds import WasteDetectionThresholds
from app.intelligence.waste_detection.waste_analyzer import WasteAnalyzer
from app.models.analysis import AnalysisRunRecord, WasteFindingRecord
from app.repositories.analysis_repository import AnalysisRepository
from app.schemas.analysis import (
    AnalysisRunCreateRequest,
    AnalysisRunDetailResponse,
    AnalysisRunListResponse,
    AnalysisRunResponse,
    WasteFindingListResponse,
    WasteFindingResponse,
)
from app.services.telemetry_service import resolve_time_window


def _to_run_response(rec: AnalysisRunRecord) -> AnalysisRunResponse:
    return AnalysisRunResponse(
        id=rec.id,
        analysis_type=rec.analysis_type,
        requested_signals=rec.requested_signals,
        requested_services=rec.requested_services,
        service_namespace=rec.service_namespace,
        window_start=rec.window_start,
        window_end=rec.window_end,
        window_preset=rec.window_preset,
        algorithm_version=rec.algorithm_version,
        config_fingerprint=rec.config_fingerprint,
        status=rec.status,
        started_at=rec.started_at,
        completed_at=rec.completed_at,
        duration_ms=rec.duration_ms,
        source_availability=rec.source_availability,
        summary_metrics=rec.summary_metrics,
        findings_count=rec.findings_count,
        warnings=rec.warnings,
        error_message=rec.error_message,
        created_at=rec.created_at,
    )


def _to_finding_response(rec: WasteFindingRecord) -> WasteFindingResponse:
    return WasteFindingResponse(
        id=rec.id,
        analysis_run_id=rec.analysis_run_id,
        finding_key=rec.finding_key,
        signal_type=rec.signal_type,
        finding_category=rec.finding_category,
        service_id=rec.service_id,
        service_name=rec.service_name,
        service_namespace=rec.service_namespace,
        target_identifier=rec.target_identifier,
        title=rec.title,
        explanation=rec.explanation,
        observed_measurements=rec.observed_measurements,
        supporting_evidence=rec.supporting_evidence,
        measurement_units=rec.measurement_units,
        sample_size=rec.sample_size,
        coverage=rec.coverage,
        measurement_completeness=rec.measurement_completeness,
        waste_severity=rec.waste_severity,
        confidence=rec.confidence,
        diagnostic_risk=rec.diagnostic_risk,
        protection_status=rec.protection_status,
        protection_reasons=rec.protection_reasons,
        potential_optimisation=rec.potential_optimisation,
        limitations=rec.limitations,
        created_at=rec.created_at,
    )


class AnalysisService:
    """Coordinates bounded waste-detection runs, concurrency limits, and persistence."""

    def __init__(
        self,
        *,
        settings: Settings,
        thresholds: WasteDetectionThresholds,
        waste_analyzer: WasteAnalyzer,
        session_factory: sessionmaker[Session],
    ) -> None:
        self._settings = settings
        self._thresholds = thresholds
        self._analyzer = waste_analyzer
        self._session_factory = session_factory
        self._semaphore = asyncio.Semaphore(thresholds.max_analysis_concurrency)

    def _persist_run_and_findings(
        self,
        *,
        run_id: str,
        req: AnalysisRunCreateRequest,
        namespace: str,
        summary_domain: Any,
    ) -> AnalysisRunDetailResponse:
        with self._session_factory() as session:
            try:
                repo = AnalysisRepository(session)
                run_rec = AnalysisRunRecord(
                    id=run_id,
                    analysis_type=summary_domain.analysis_type,
                    requested_signals=list(summary_domain.requested_signals),
                    requested_services=list(summary_domain.requested_services),
                    service_namespace=namespace,
                    window_start=summary_domain.window_start,
                    window_end=summary_domain.window_end,
                    window_preset=summary_domain.window_preset,
                    algorithm_version=summary_domain.algorithm_version,
                    config_fingerprint=summary_domain.config_fingerprint,
                    thresholds_snapshot=self._thresholds.model_dump(mode="json"),
                    status=summary_domain.status,
                    started_at=summary_domain.started_at,
                    completed_at=summary_domain.completed_at,
                    duration_ms=summary_domain.duration_ms,
                    source_availability=summary_domain.source_availability,
                    summary_metrics=summary_domain.summary_metrics,
                    findings_count=len(summary_domain.findings),
                    warnings=summary_domain.warnings,
                    error_message=summary_domain.error_message,
                )
                repo.create_run(run_rec)

                finding_recs: list[WasteFindingRecord] = []
                for f in summary_domain.findings:
                    finding_recs.append(
                        WasteFindingRecord(
                            id=str(uuid.uuid4()),
                            analysis_run_id=run_id,
                            finding_key=f.finding_key,
                            signal_type=f.signal_type,
                            finding_category=f.finding_category,
                            service_id=f.service_id,
                            service_name=f.service_name,
                            service_namespace=f.service_namespace,
                            target_identifier=f.target_identifier,
                            title=f.title,
                            explanation=f.explanation,
                            observed_measurements=f.observed_measurements,
                            supporting_evidence=f.supporting_evidence,
                            measurement_units=f.measurement_units,
                            sample_size=f.sample_size,
                            coverage=f.coverage,
                            measurement_completeness=f.measurement_completeness,
                            waste_severity=f.waste_severity,
                            confidence=f.confidence,
                            diagnostic_risk=f.diagnostic_risk,
                            protection_status=f.protection_status,
                            protection_reasons=f.protection_reasons,
                            potential_optimisation=f.potential_optimisation,
                            limitations=f.limitations,
                        )
                    )
                repo.add_findings(finding_recs)
                session.commit()
                session.refresh(run_rec)
                for fr in finding_recs:
                    session.refresh(fr)
                base = _to_run_response(run_rec)
                return AnalysisRunDetailResponse(
                    **base.model_dump(),
                    findings=[_to_finding_response(fr) for fr in finding_recs],
                )
            except Exception:
                session.rollback()
                raise

    async def execute_run(self, req: AnalysisRunCreateRequest) -> AnalysisRunDetailResponse:
        """Validate scope, enforce concurrency and deadline, execute analysis, and persist."""
        if (
            req.service_names is not None
            and len(req.service_names) > self._thresholds.max_services_per_analysis
        ):
            raise InvalidQueryError(
                "analysis",
                f"service_names exceeds max_services_per_analysis "
                f"({self._thresholds.max_services_per_analysis}).",
            )

        start_utc, end_utc, _ = resolve_time_window(
            window=req.window,
            start=req.start,
            end=req.end,
            settings=self._settings,
        )
        if (
            end_utc - start_utc
        ).total_seconds() > self._thresholds.max_analysis_window_hours * 3600:
            raise InvalidQueryError(
                "analysis",
                f"Requested window exceeds max_analysis_window_hours "
                f"({self._thresholds.max_analysis_window_hours}h).",
            )

        if self._semaphore.locked():
            raise ConflictError("Maximum concurrent analysis runs reached; please retry shortly.")

        run_id = str(uuid.uuid4())
        ns = req.service_namespace or self._settings.default_service_namespace
        preset = None if (req.start and req.end) else req.window

        async with self._semaphore:
            summary = await self._analyzer.analyze(
                start=start_utc,
                end=end_utc,
                window_preset=preset,
                signals=list(req.signals),
                service_names=req.service_names,
                service_namespace=ns,
                timeout_seconds=self._thresholds.analysis_timeout_seconds,
            )

        return await anyio.to_thread.run_sync(
            lambda: self._persist_run_and_findings(
                run_id=run_id, req=req, namespace=ns, summary_domain=summary
            )
        )

    async def list_runs(
        self, *, status: str | None = None, limit: int = 20, offset: int = 0
    ) -> AnalysisRunListResponse:
        def _query() -> tuple[list[AnalysisRunRecord], int]:
            with self._session_factory() as session:
                repo = AnalysisRepository(session)
                return repo.list_runs(status=status, limit=limit, offset=offset)

        rows, total = await anyio.to_thread.run_sync(_query)
        return AnalysisRunListResponse(
            total=total,
            limit=limit,
            offset=offset,
            runs=[_to_run_response(r) for r in rows],
        )

    async def get_run_detail(self, analysis_id: str) -> AnalysisRunDetailResponse:
        def _query() -> tuple[AnalysisRunRecord | None, list[WasteFindingRecord]]:
            with self._session_factory() as session:
                repo = AnalysisRepository(session)
                run_rec = repo.get_run(analysis_id)
                if run_rec is None:
                    return None, []
                findings, _ = repo.list_findings(analysis_run_id=analysis_id, limit=500, offset=0)
                return run_rec, findings

        run_rec, findings = await anyio.to_thread.run_sync(_query)
        if run_rec is None:
            raise NotFoundError(f"Analysis run '{analysis_id}' not found.")
        base = _to_run_response(run_rec)
        return AnalysisRunDetailResponse(
            **base.model_dump(),
            findings=[_to_finding_response(f) for f in findings],
        )

    async def list_findings(
        self,
        *,
        analysis_run_id: str | None = None,
        service_id: str | None = None,
        signal_type: str | None = None,
        finding_category: str | None = None,
        confidence: str | None = None,
        diagnostic_risk: str | None = None,
        protection_status: str | None = None,
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
        require_run_exists: bool = False,
    ) -> WasteFindingListResponse:
        def _query() -> tuple[bool, list[WasteFindingRecord], int]:
            with self._session_factory() as session:
                repo = AnalysisRepository(session)
                if require_run_exists and analysis_run_id and repo.get_run(analysis_run_id) is None:
                    return False, [], 0
                rows, total = repo.list_findings(
                    analysis_run_id=analysis_run_id,
                    service_id=service_id,
                    signal_type=signal_type,
                    finding_category=finding_category,
                    confidence=confidence,
                    diagnostic_risk=diagnostic_risk,
                    protection_status=protection_status,
                    created_after=created_after,
                    created_before=created_before,
                    limit=limit,
                    offset=offset,
                )
                return True, rows, total

        exists, rows, total = await anyio.to_thread.run_sync(_query)
        if not exists:
            raise NotFoundError(f"Analysis run '{analysis_run_id}' not found.")
        return WasteFindingListResponse(
            total=total,
            limit=limit,
            offset=offset,
            findings=[_to_finding_response(r) for r in rows],
        )

    async def get_finding_detail(self, finding_id: str) -> WasteFindingResponse:
        def _query() -> WasteFindingRecord | None:
            with self._session_factory() as session:
                return AnalysisRepository(session).get_finding(finding_id)

        rec = await anyio.to_thread.run_sync(_query)
        if rec is None:
            raise NotFoundError(f"Waste finding '{finding_id}' not found.")
        return _to_finding_response(rec)
