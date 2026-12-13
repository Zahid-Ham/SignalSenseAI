"""Application service for pricing profiles, cost snapshots, savings, and simulations."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.exceptions import InvalidQueryError, NotFoundError
from app.intelligence.cost_estimation.cost_estimator import CostEstimator
from app.intelligence.cost_estimation.models import CostSnapshotDomain
from app.intelligence.cost_estimation.pricing_engine import (
    PricingProfileSpec,
    load_default_pricing_spec,
)
from app.intelligence.cost_estimation.savings_estimator import SavingsEstimator
from app.intelligence.cost_estimation.volume_estimator import VolumeEstimator
from app.models.cost import CostSnapshotRecord, SavingsEstimateRecord
from app.models.pricing import PricingProfileRecord, PricingSnapshotRecord
from app.repositories.analysis_repository import AnalysisRepository
from app.repositories.cost_repository import CostRepository
from app.repositories.pricing_repository import PricingRepository
from app.schemas.cost import (
    CostEstimateCreateRequest,
    CostSnapshotListResponse,
    CostSnapshotResponse,
    PricingProfileListResponse,
    PricingProfileResponse,
    PricingProfileUpdateRequest,
    SavingsEstimateResponse,
    WhatIfSimulationRequest,
    WhatIfSimulationResponse,
)
from app.services.telemetry_service import resolve_time_window


def _to_pricing_response(
    prof: PricingProfileRecord, snap: PricingSnapshotRecord
) -> PricingProfileResponse:
    return PricingProfileResponse(
        id=prof.id,
        profile_name=prof.profile_name,
        description=prof.description,
        currency=prof.currency,
        pricing_model_type=prof.pricing_model_type,
        pricing_version=prof.pricing_version,
        source_description=prof.source_description,
        is_illustrative=prof.is_illustrative,
        is_active=prof.is_active,
        snapshot_id=snap.id,
        snapshot_hash=snap.snapshot_hash,
        spec=PricingProfileSpec.model_validate(prof.spec_json),
        created_at=prof.created_at,
        updated_at=prof.updated_at,
    )


def _to_cost_response(rec: CostSnapshotRecord) -> CostSnapshotResponse:
    return CostSnapshotResponse(
        id=rec.id,
        pricing_profile_id=rec.pricing_profile_id,
        pricing_snapshot_id=rec.pricing_snapshot_id,
        analysis_run_id=rec.analysis_run_id,
        service_namespace=rec.service_namespace,
        window_start=rec.window_start,
        window_end=rec.window_end,
        window_preset=rec.window_preset,
        observation_seconds=rec.observation_seconds,
        currency=rec.currency,
        is_illustrative=rec.is_illustrative,
        completeness=rec.completeness,
        observed_window_total_cost=rec.observed_window_total_cost,
        daily_total_cost=rec.daily_total_cost,
        monthly_total_cost=rec.monthly_total_cost,
        unattributed_monthly_cost=rec.unattributed_monthly_cost,
        components=rec.components_json,
        signal_breakdown=rec.signal_breakdown_json,
        service_attributions=rec.service_attributions_json,
        provenance=rec.provenance_json,
        warnings=rec.warnings_json,
        algorithm_version=rec.algorithm_version,
        created_at=rec.created_at,
    )


def _to_savings_response(rec: SavingsEstimateRecord) -> SavingsEstimateResponse:
    return SavingsEstimateResponse(
        id=rec.id,
        cost_snapshot_id=rec.cost_snapshot_id,
        analysis_run_id=rec.analysis_run_id,
        pricing_snapshot_id=rec.pricing_snapshot_id,
        currency=rec.currency,
        baseline_monthly_cost=rec.baseline_monthly_cost,
        conservative_monthly_savings=rec.conservative_monthly_savings,
        base_monthly_savings=rec.base_monthly_savings,
        optimistic_monthly_savings=rec.optimistic_monthly_savings,
        protected_findings_excluded=rec.protected_findings_excluded,
        eligible_findings_used=rec.eligible_findings_used,
        items=rec.items_json,
        calculation_version=rec.calculation_version,
        created_at=rec.created_at,
    )


class CostService:
    """Coordinates pricing profiles, volume collection, cost estimation, and simulations."""

    def __init__(
        self,
        *,
        settings: Settings,
        volume_estimator: VolumeEstimator,
        cost_estimator: CostEstimator,
        savings_estimator: SavingsEstimator,
        session_factory: sessionmaker[Session],
        default_pricing_path: Path | None = None,
    ) -> None:
        self._settings = settings
        self._volumes = volume_estimator
        self._costs = cost_estimator
        self._savings = savings_estimator
        self._session_factory = session_factory
        self._default_pricing_path = default_pricing_path

    def _ensure_default_pricing(
        self, session: Session
    ) -> tuple[PricingProfileRecord, PricingSnapshotRecord]:
        repo = PricingRepository(session)
        active = repo.get_active_profile()
        if active is not None:
            snap = repo.get_latest_snapshot(active.id)
            if snap is not None:
                return active, snap

        spec = load_default_pricing_spec(self._default_pricing_path)
        existing = repo.get_profile_by_name(spec.profile_name)
        if existing is not None:
            existing.is_active = True
            snap = repo.get_latest_snapshot(existing.id)
            if snap is None:
                snap = PricingSnapshotRecord(
                    id=str(uuid.uuid4()),
                    profile_id=existing.id,
                    profile_name=existing.profile_name,
                    pricing_version=existing.pricing_version,
                    currency=existing.currency,
                    is_illustrative=existing.is_illustrative,
                    spec_json=existing.spec_json,
                    snapshot_hash=existing.snapshot_hash,
                )
                repo.create_snapshot(snap)
            session.commit()
            return existing, snap

        prof_id = str(uuid.uuid4())
        spec_json = spec.model_dump(mode="json")
        snap_hash = spec.snapshot_hash()
        prof = PricingProfileRecord(
            id=prof_id,
            profile_name=spec.profile_name,
            description=spec.description,
            currency=spec.currency,
            pricing_model_type=spec.pricing_model_type,
            pricing_version=spec.pricing_version,
            source_description=spec.source_description,
            is_illustrative=spec.is_illustrative,
            is_active=True,
            spec_json=spec_json,
            snapshot_hash=snap_hash,
        )
        repo.save_profile(prof)
        snap = PricingSnapshotRecord(
            id=str(uuid.uuid4()),
            profile_id=prof_id,
            profile_name=spec.profile_name,
            pricing_version=spec.pricing_version,
            currency=spec.currency,
            is_illustrative=spec.is_illustrative,
            spec_json=spec_json,
            snapshot_hash=snap_hash,
        )
        repo.create_snapshot(snap)
        session.commit()
        session.refresh(prof)
        session.refresh(snap)
        return prof, snap

    async def get_active_pricing(self) -> PricingProfileResponse:
        def _run() -> PricingProfileResponse:
            with self._session_factory() as session:
                prof, snap = self._ensure_default_pricing(session)
                return _to_pricing_response(prof, snap)

        return await anyio.to_thread.run_sync(_run)

    async def list_pricing_profiles(self) -> PricingProfileListResponse:
        def _run() -> PricingProfileListResponse:
            with self._session_factory() as session:
                self._ensure_default_pricing(session)
                repo = PricingRepository(session)
                profiles = repo.list_profiles()
                out: list[PricingProfileResponse] = []
                for p in profiles:
                    snap = repo.get_latest_snapshot(p.id)
                    if snap is not None:
                        out.append(_to_pricing_response(p, snap))
                return PricingProfileListResponse(total=len(out), profiles=out)

        return await anyio.to_thread.run_sync(_run)

    async def get_pricing_profile(self, profile_id: str) -> PricingProfileResponse:
        def _run() -> PricingProfileResponse:
            with self._session_factory() as session:
                self._ensure_default_pricing(session)
                repo = PricingRepository(session)
                p = repo.get_profile(profile_id)
                if p is None:
                    raise NotFoundError(f"Pricing profile '{profile_id}' not found.")
                snap = repo.get_latest_snapshot(p.id)
                if snap is None:
                    raise NotFoundError(f"Pricing snapshot for '{profile_id}' not found.")
                return _to_pricing_response(p, snap)

        return await anyio.to_thread.run_sync(_run)

    async def update_pricing(self, req: PricingProfileUpdateRequest) -> PricingProfileResponse:
        def _run() -> PricingProfileResponse:
            with self._session_factory() as session:
                self._ensure_default_pricing(session)
                repo = PricingRepository(session)
                spec = req.spec
                spec_json = spec.model_dump(mode="json")
                snap_hash = spec.snapshot_hash()

                if req.activate:
                    for p in repo.list_profiles():
                        p.is_active = False

                existing = repo.get_profile_by_name(spec.profile_name)
                if existing is not None:
                    existing.description = spec.description
                    existing.currency = spec.currency
                    existing.pricing_model_type = spec.pricing_model_type
                    existing.pricing_version = spec.pricing_version
                    existing.source_description = spec.source_description
                    existing.is_illustrative = spec.is_illustrative
                    existing.is_active = req.activate
                    existing.spec_json = spec_json
                    existing.snapshot_hash = snap_hash
                    existing.updated_at = datetime.now(UTC)
                    prof = existing
                else:
                    prof = PricingProfileRecord(
                        id=str(uuid.uuid4()),
                        profile_name=spec.profile_name,
                        description=spec.description,
                        currency=spec.currency,
                        pricing_model_type=spec.pricing_model_type,
                        pricing_version=spec.pricing_version,
                        source_description=spec.source_description,
                        is_illustrative=spec.is_illustrative,
                        is_active=req.activate,
                        spec_json=spec_json,
                        snapshot_hash=snap_hash,
                    )
                    repo.save_profile(prof)

                snap = PricingSnapshotRecord(
                    id=str(uuid.uuid4()),
                    profile_id=prof.id,
                    profile_name=prof.profile_name,
                    pricing_version=prof.pricing_version,
                    currency=prof.currency,
                    is_illustrative=prof.is_illustrative,
                    spec_json=spec_json,
                    snapshot_hash=snap_hash,
                )
                repo.create_snapshot(snap)
                session.commit()
                session.refresh(prof)
                session.refresh(snap)
                return _to_pricing_response(prof, snap)

        return await anyio.to_thread.run_sync(_run)

    async def create_estimate(self, req: CostEstimateCreateRequest) -> CostSnapshotResponse:
        start_utc, end_utc, _ = resolve_time_window(
            window=req.window, start=req.start, end=req.end, settings=self._settings
        )
        ns = req.service_namespace or self._settings.default_service_namespace
        preset = None if (req.start and req.end) else req.window

        def _load_inputs() -> tuple[str, str, PricingProfileSpec, list[dict[str, Any]], str | None]:
            with self._session_factory() as session:
                prof, snap = self._ensure_default_pricing(session)
                prepo = PricingRepository(session)
                if req.pricing_profile_id:
                    target = prepo.get_profile(req.pricing_profile_id)
                    if target is None:
                        raise NotFoundError(
                            f"Pricing profile '{req.pricing_profile_id}' not found."
                        )
                    tsnap = prepo.get_latest_snapshot(target.id)
                    if tsnap is None:
                        raise NotFoundError(
                            f"Pricing snapshot for '{req.pricing_profile_id}' not found."
                        )
                    prof, snap = target, tsnap

                spec = PricingProfileSpec.model_validate(snap.spec_json)
                findings_dicts: list[dict[str, Any]] = []
                used_run_id = req.analysis_run_id
                if req.include_savings:
                    arepo = AnalysisRepository(session)
                    if used_run_id is None:
                        runs, _ = arepo.list_runs(limit=1, offset=0)
                        if runs:
                            used_run_id = runs[0].id
                    elif arepo.get_run(used_run_id) is None:
                        raise NotFoundError(f"Analysis run '{used_run_id}' not found.")
                    if used_run_id:
                        f_recs, _ = arepo.list_findings(analysis_run_id=used_run_id, limit=500)
                        findings_dicts = [
                            {
                                "id": f.id,
                                "finding_key": f.finding_key,
                                "signal_type": f.signal_type,
                                "service_id": f.service_id,
                                "target_identifier": f.target_identifier,
                                "observed_measurements": f.observed_measurements,
                                "supporting_evidence": f.supporting_evidence,
                                "protection_status": f.protection_status,
                            }
                            for f in f_recs
                        ]
                return prof.id, snap.id, spec, findings_dicts, used_run_id

        prof_id, snap_id, spec, findings_dicts, used_run_id = await anyio.to_thread.run_sync(
            _load_inputs
        )

        volumes = await self._volumes.estimate(
            start=start_utc, end=end_utc, pricing=spec, service_namespace=ns
        )
        cost_domain = self._costs.estimate_costs(
            volumes=volumes, pricing=spec, pricing_profile_id=prof_id
        )

        def _persist() -> CostSnapshotResponse:
            with self._session_factory() as session:
                try:
                    crepo = CostRepository(session)
                    c_id = str(uuid.uuid4())
                    c_rec = CostSnapshotRecord(
                        id=c_id,
                        pricing_profile_id=prof_id,
                        pricing_snapshot_id=snap_id,
                        analysis_run_id=used_run_id,
                        service_namespace=ns,
                        window_start=cost_domain.window_start,
                        window_end=cost_domain.window_end,
                        window_preset=preset,
                        observation_seconds=str(cost_domain.observation_seconds),
                        currency=cost_domain.currency,
                        is_illustrative=cost_domain.is_illustrative,
                        completeness=cost_domain.completeness,
                        observed_window_total_cost=(
                            str(cost_domain.observed_window_total_cost)
                            if cost_domain.observed_window_total_cost is not None
                            else None
                        ),
                        daily_total_cost=(
                            str(cost_domain.daily_total_cost)
                            if cost_domain.daily_total_cost is not None
                            else None
                        ),
                        monthly_total_cost=(
                            str(cost_domain.monthly_total_cost)
                            if cost_domain.monthly_total_cost is not None
                            else None
                        ),
                        unattributed_monthly_cost=str(cost_domain.unattributed_monthly_cost),
                        components_json=[c.model_dump(mode="json") for c in cost_domain.components],
                        signal_breakdown_json=cost_domain.signal_breakdown,
                        service_attributions_json=[
                            s.model_dump(mode="json") for s in cost_domain.service_attributions
                        ],
                        provenance_json=[p.model_dump(mode="json") for p in cost_domain.provenance],
                        warnings_json=cost_domain.warnings,
                        algorithm_version=cost_domain.algorithm_version,
                    )
                    crepo.create_snapshot(c_rec)

                    if req.include_savings and cost_domain.monthly_total_cost is not None:
                        sav = self._savings.estimate_savings(
                            cost_snapshot=cost_domain, pricing=spec, findings=findings_dicts
                        )
                        s_rec = SavingsEstimateRecord(
                            id=str(uuid.uuid4()),
                            cost_snapshot_id=c_id,
                            analysis_run_id=used_run_id,
                            pricing_snapshot_id=snap_id,
                            currency=sav["currency"],
                            baseline_monthly_cost=str(sav["baseline_monthly_cost"]),
                            conservative_monthly_savings=str(sav["conservative_monthly_savings"]),
                            base_monthly_savings=str(sav["base_monthly_savings"]),
                            optimistic_monthly_savings=str(sav["optimistic_monthly_savings"]),
                            protected_findings_excluded=sav["protected_findings_excluded"],
                            eligible_findings_used=sav["eligible_findings_used"],
                            items_json=[i.model_dump(mode="json") for i in sav["items"]],
                            calculation_version=self._savings.calculation_version,
                        )
                        crepo.create_savings(s_rec)

                    session.commit()
                    session.refresh(c_rec)
                    return _to_cost_response(c_rec)
                except Exception:
                    session.rollback()
                    raise

        return await anyio.to_thread.run_sync(_persist)

    async def get_latest_snapshot(self) -> CostSnapshotResponse:
        def _q() -> CostSnapshotResponse:
            with self._session_factory() as session:
                rec = CostRepository(session).get_latest_snapshot()
                if rec is None:
                    raise NotFoundError(
                        "No persisted cost snapshot exists yet. POST /api/v1/costs/estimates first."
                    )
                return _to_cost_response(rec)

        return await anyio.to_thread.run_sync(_q)

    async def get_snapshot(self, estimate_id: str) -> CostSnapshotResponse:
        def _q() -> CostSnapshotResponse:
            with self._session_factory() as session:
                rec = CostRepository(session).get_snapshot(estimate_id)
                if rec is None:
                    raise NotFoundError(f"Cost estimate '{estimate_id}' not found.")
                return _to_cost_response(rec)

        return await anyio.to_thread.run_sync(_q)

    async def list_snapshots(
        self,
        *,
        pricing_profile_id: str | None = None,
        analysis_run_id: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> CostSnapshotListResponse:
        def _q() -> CostSnapshotListResponse:
            with self._session_factory() as session:
                rows, total = CostRepository(session).list_snapshots(
                    pricing_profile_id=pricing_profile_id,
                    analysis_run_id=analysis_run_id,
                    limit=limit,
                    offset=offset,
                )
                return CostSnapshotListResponse(
                    total=total,
                    limit=limit,
                    offset=offset,
                    estimates=[_to_cost_response(r) for r in rows],
                )

        return await anyio.to_thread.run_sync(_q)

    async def get_latest_savings(
        self, *, cost_snapshot_id: str | None = None
    ) -> SavingsEstimateResponse:
        def _q() -> SavingsEstimateResponse:
            with self._session_factory() as session:
                rec = CostRepository(session).get_latest_savings(cost_snapshot_id)
                if rec is None:
                    raise NotFoundError("No persisted savings estimate found.")
                return _to_savings_response(rec)

        return await anyio.to_thread.run_sync(_q)

    async def simulate_what_if(self, req: WhatIfSimulationRequest) -> WhatIfSimulationResponse:
        def _run() -> WhatIfSimulationResponse:
            with self._session_factory() as session:
                crepo = CostRepository(session)
                prepo = PricingRepository(session)
                arepo = AnalysisRepository(session)

                c_rec = (
                    crepo.get_snapshot(req.cost_snapshot_id)
                    if req.cost_snapshot_id
                    else crepo.get_latest_snapshot()
                )
                if c_rec is None:
                    raise NotFoundError(
                        "No cost snapshot available for simulation. "
                        "Create one via POST /api/v1/costs/estimates."
                    )

                if req.pricing_profile_id:
                    p = prepo.get_profile(req.pricing_profile_id)
                    if p is None:
                        raise NotFoundError(
                            f"Pricing profile '{req.pricing_profile_id}' not found."
                        )
                    psnap = prepo.get_latest_snapshot(p.id)
                else:
                    psnap = prepo.get_snapshot(c_rec.pricing_snapshot_id)

                if psnap is None:
                    raise NotFoundError("Pricing snapshot not found for simulation.")

                spec = PricingProfileSpec.model_validate(psnap.spec_json)
                if req.metric_retention_days is not None:
                    spec = spec.model_copy(
                        update={"metric_retention_days": req.metric_retention_days}
                    )
                if req.log_retention_days is not None:
                    spec = spec.model_copy(update={"log_retention_days": req.log_retention_days})
                if req.trace_retention_days is not None:
                    spec = spec.model_copy(
                        update={"trace_retention_days": req.trace_retention_days}
                    )

                run_id = req.analysis_run_id or c_rec.analysis_run_id
                findings_dicts: list[dict[str, Any]] = []
                if run_id:
                    if arepo.get_run(run_id) is None:
                        raise NotFoundError(f"Analysis run '{run_id}' not found.")
                    f_recs, _ = arepo.list_findings(analysis_run_id=run_id, limit=500)
                    findings_dicts = [
                        {
                            "id": f.id,
                            "finding_key": f.finding_key,
                            "signal_type": f.signal_type,
                            "service_id": f.service_id,
                            "target_identifier": f.target_identifier,
                            "observed_measurements": f.observed_measurements,
                            "supporting_evidence": f.supporting_evidence,
                            "protection_status": f.protection_status,
                        }
                        for f in f_recs
                    ]

                # Reconstruct CostSnapshotDomain from persisted record
                cost_domain = CostSnapshotDomain(
                    window_start=c_rec.window_start,
                    window_end=c_rec.window_end,
                    observation_seconds=Decimal(c_rec.observation_seconds),
                    pricing_profile_id=c_rec.pricing_profile_id,
                    pricing_profile_name=psnap.profile_name,
                    pricing_version=psnap.pricing_version,
                    currency=c_rec.currency,
                    is_illustrative=c_rec.is_illustrative,
                    completeness=c_rec.completeness,  # type: ignore[arg-type]
                    components=c_rec.components_json,
                    signal_breakdown=c_rec.signal_breakdown_json,
                    service_attributions=c_rec.service_attributions_json,
                    unattributed_monthly_cost=Decimal(c_rec.unattributed_monthly_cost),
                    observed_window_total_cost=(
                        Decimal(c_rec.observed_window_total_cost)
                        if c_rec.observed_window_total_cost is not None
                        else None
                    ),
                    daily_total_cost=(
                        Decimal(c_rec.daily_total_cost)
                        if c_rec.daily_total_cost is not None
                        else None
                    ),
                    monthly_total_cost=(
                        Decimal(c_rec.monthly_total_cost)
                        if c_rec.monthly_total_cost is not None
                        else None
                    ),
                    warnings=c_rec.warnings_json,
                )
                if cost_domain.monthly_total_cost is None:
                    raise InvalidQueryError(
                        "costs", "Cannot simulate savings on an unavailable cost baseline."
                    )

                sim = self._savings.simulate_what_if(
                    cost_snapshot=cost_domain,
                    pricing=spec,
                    findings=findings_dicts,
                    healthy_trace_retention_fraction=req.healthy_trace_retention_fraction,
                    eligible_log_reduction_fraction=req.eligible_log_reduction_fraction,
                    candidate_metric_series_reduction_fraction=req.candidate_metric_series_reduction_fraction,
                )
                return WhatIfSimulationResponse(
                    cost_snapshot_id=c_rec.id,
                    analysis_run_id=run_id,
                    pricing_profile_id=req.pricing_profile_id or c_rec.pricing_profile_id,
                    baseline_monthly_cost=str(sim["baseline_monthly_cost"]),
                    projected_monthly_cost=str(sim["projected_monthly_cost"]),
                    potential_monthly_savings=str(sim["potential_monthly_savings"]),
                    savings_percentage=sim["savings_percentage"],
                    currency=sim["currency"],
                    signal_savings={k: str(v) for k, v in sim["signal_savings"].items()},
                    protected_findings_excluded=sim["protected_findings_excluded"],
                    assumptions=sim["assumptions"],
                    warnings=sim["warnings"],
                    limitations=sim["limitations"],
                )

        return await anyio.to_thread.run_sync(_run)
