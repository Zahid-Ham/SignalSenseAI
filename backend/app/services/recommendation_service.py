"""Application service orchestrating explainable recommendations, reevaluation, and review."""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import anyio
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.exceptions import ConflictError, InvalidQueryError, NotFoundError
from app.intelligence.cost_estimation.models import CostSnapshotDomain
from app.intelligence.cost_estimation.pricing_engine import PricingProfileSpec
from app.intelligence.recommendations.models import (
    PolicyHandoffContract,
    ProposedActionSpec,
    RecommendationDomain,
)
from app.intelligence.recommendations.recommendation_engine import RecommendationEngine
from app.intelligence.recommendations.thresholds import RecommendationThresholds
from app.models.recommendation import (
    RecommendationRecord,
    RecommendationReviewEventRecord,
    RecommendationRunRecord,
)
from app.repositories.analysis_repository import AnalysisRepository
from app.repositories.cost_repository import CostRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.pricing_repository import PricingRepository
from app.repositories.recommendation_repository import RecommendationRepository
from app.schemas.recommendation import (
    RecommendationDismissRequest,
    RecommendationEventResponse,
    RecommendationGenerateRequest,
    RecommendationListResponse,
    RecommendationResponse,
    RecommendationReviewRequest,
    RecommendationRunListResponse,
    RecommendationRunResponse,
    RecommendationSummaryResponse,
)
from app.services.incident_service import IncidentService


def _to_rec_response(rec: RecommendationRecord) -> RecommendationResponse:
    return RecommendationResponse(
        id=rec.id,
        generation_run_id=rec.generation_run_id,
        fingerprint=rec.fingerprint,
        version=rec.version,
        category=rec.category,
        signal_type=rec.signal_type,
        service_id=rec.service_id,
        service_name=rec.service_name,
        service_namespace=rec.service_namespace,
        target_identifier=rec.target_identifier,
        title=rec.title,
        problem_description=rec.problem_description,
        proposed_optimisation=rec.proposed_optimisation,
        analysis_run_id=rec.analysis_run_id,
        related_finding_ids=rec.related_finding_ids_json,
        cost_snapshot_id=rec.cost_snapshot_id,
        pricing_snapshot_id=rec.pricing_snapshot_id,
        health_evaluation_id=rec.health_evaluation_id,
        supporting_evidence=rec.supporting_evidence_json,
        observed_quantities=rec.observed_quantities_json,
        projected_quantities=rec.projected_quantities_json,
        estimated_financial_impact=rec.estimated_financial_impact_json,
        currency=rec.currency,
        diagnostic_risk=rec.diagnostic_risk,
        risk_reasons=rec.risk_reasons_json,
        evidence_confidence=rec.evidence_confidence,
        eligibility_status=rec.eligibility_status,
        eligibility_reasons=rec.eligibility_reasons_json,
        review_status=rec.review_status,
        priority_tier=rec.priority_tier,
        priority_score=rec.priority_score,
        protection_constraints=rec.protection_constraints_json,
        proposed_action=rec.proposed_action_json,
        explanation=rec.explanation_json,
        freshness=rec.freshness_json,
        dismissal_reason=rec.dismissal_reason,
        review_notes=rec.review_notes,
        algorithm_version=rec.algorithm_version,
        config_fingerprint=rec.config_fingerprint,
        last_evaluated_at=rec.last_evaluated_at,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
    )


def _to_run_response(rec: RecommendationRunRecord) -> RecommendationRunResponse:
    return RecommendationRunResponse(
        id=rec.id,
        analysis_run_id=rec.analysis_run_id,
        cost_snapshot_id=rec.cost_snapshot_id,
        health_evaluation_id=rec.health_evaluation_id,
        total_generated=rec.total_generated,
        eligible_count=rec.eligible_count,
        deferred_count=rec.deferred_count,
        blocked_count=rec.blocked_count,
        manual_review_count=rec.manual_review_count,
        duration_ms=rec.duration_ms,
        status=rec.status,
        warnings=rec.warnings,
        algorithm_version=rec.algorithm_version,
        config_fingerprint=rec.config_fingerprint,
        created_at=rec.created_at,
    )


class RecommendationService:
    """Coordinates evidence loading, recommendation generation, reevaluation, and review."""

    def __init__(
        self,
        *,
        settings: Settings,
        thresholds: RecommendationThresholds,
        engine: RecommendationEngine,
        incident_service: IncidentService,
        session_factory: sessionmaker[Session],
    ) -> None:
        self._settings = settings
        self._t = thresholds
        self._engine = engine
        self._incident_service = incident_service
        self._session_factory = session_factory
        self._gen_lock = asyncio.Semaphore(1)

    async def generate(
        self, req: RecommendationGenerateRequest | None = None
    ) -> RecommendationRunResponse:
        if self._gen_lock.locked():
            raise ConflictError("Recommendation generation is already in progress.")

        req = req or RecommendationGenerateRequest()
        async with self._gen_lock:
            t0 = time.perf_counter()
            now_utc = datetime.now(UTC)
            _, health_contract = await self._incident_service.get_summary_and_governor_contract()

            def _run() -> RecommendationRunResponse:
                with self._session_factory() as session:
                    try:
                        arepo = AnalysisRepository(session)
                        crepo = CostRepository(session)
                        prepo = PricingRepository(session)
                        irepo = IncidentRepository(session)
                        rrepo = RecommendationRepository(session)

                        # 1) Load analysis run + findings
                        if req.analysis_run_id:
                            arun = arepo.get_run(req.analysis_run_id)
                            if arun is None:
                                raise NotFoundError(
                                    f"Analysis run '{req.analysis_run_id}' not found."
                                )
                        else:
                            runs, _ = arepo.list_runs(limit=1, offset=0)
                            if not runs:
                                raise NotFoundError(
                                    "No persisted analysis run exists. "
                                    "POST /api/v1/analysis/runs first."
                                )
                            arun = runs[0]

                        f_recs, _ = arepo.list_findings(
                            analysis_run_id=arun.id, service_id=req.service_id, limit=500
                        )
                        findings_dicts = [
                            {
                                "id": f.id,
                                "finding_key": f.finding_key,
                                "signal_type": f.signal_type,
                                "finding_category": f.finding_category,
                                "service_id": f.service_id,
                                "service_name": f.service_name,
                                "service_namespace": f.service_namespace,
                                "target_identifier": f.target_identifier,
                                "title": f.title,
                                "explanation": f.explanation,
                                "observed_measurements": f.observed_measurements,
                                "supporting_evidence": f.supporting_evidence,
                                "measurement_completeness": f.measurement_completeness,
                                "confidence": f.confidence,
                                "protection_status": f.protection_status,
                                "protection_reasons": f.protection_reasons,
                                "potential_optimisation": f.potential_optimisation,
                            }
                            for f in f_recs
                        ]

                        # 2) Load compatible cost snapshot & pricing snapshot (optional)
                        c_rec = (
                            crepo.get_snapshot(req.cost_snapshot_id)
                            if req.cost_snapshot_id
                            else crepo.get_latest_snapshot()
                        )
                        if req.cost_snapshot_id and c_rec is None:
                            raise NotFoundError(
                                f"Cost snapshot '{req.cost_snapshot_id}' not found."
                            )

                        cost_domain: CostSnapshotDomain | None = None
                        pricing_spec: PricingProfileSpec | None = None
                        cost_id: str | None = None
                        psnap_id: str | None = None
                        cost_created: datetime | None = None
                        warnings: list[str] = []

                        if c_rec is not None:
                            psnap = prepo.get_snapshot(c_rec.pricing_snapshot_id)
                            if psnap is not None:
                                pricing_spec = PricingProfileSpec.model_validate(psnap.spec_json)
                                cost_id = c_rec.id
                                psnap_id = psnap.id
                                cost_created = c_rec.created_at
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
                                    unattributed_monthly_cost=Decimal(
                                        c_rec.unattributed_monthly_cost
                                    ),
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
                        else:
                            warnings.append(
                                "No cost snapshot available; recommendations generated "
                                "without financial impact."
                            )

                        latest_eval = irepo.get_latest_evaluation()
                        eval_id = latest_eval.id if latest_eval else None
                        eval_at = latest_eval.completed_at if latest_eval else None

                        recs_domain: list[RecommendationDomain] = self._engine.generate(
                            now=now_utc,
                            analysis_run_id=arun.id,
                            analysis_completed_at=arun.completed_at or arun.created_at,
                            findings=findings_dicts,
                            cost_snapshot=cost_domain,
                            cost_snapshot_id=cost_id,
                            pricing=pricing_spec,
                            pricing_snapshot_id=psnap_id,
                            cost_created_at=cost_created,
                            health_contract=health_contract,
                            health_evaluation_id=eval_id,
                            health_evaluated_at=eval_at,
                        )

                        run_id = str(uuid.uuid4())
                        elig_cnt = sum(
                            1 for r in recs_domain if r.eligibility_status == "eligible_for_review"
                        )
                        def_cnt = sum(
                            1
                            for r in recs_domain
                            if r.eligibility_status.startswith("deferred_")
                            or r.eligibility_status == "stale"
                        )
                        blk_cnt = sum(
                            1 for r in recs_domain if r.eligibility_status.startswith("blocked_")
                        )
                        man_cnt = sum(
                            1
                            for r in recs_domain
                            if r.eligibility_status == "manual_review_required"
                        )

                        run_rec = RecommendationRunRecord(
                            id=run_id,
                            analysis_run_id=arun.id,
                            cost_snapshot_id=cost_id,
                            health_evaluation_id=eval_id,
                            total_generated=len(recs_domain),
                            eligible_count=elig_cnt,
                            deferred_count=def_cnt,
                            blocked_count=blk_cnt,
                            manual_review_count=man_cnt,
                            duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                            status="completed",
                            warnings=warnings,
                            algorithm_version=self._t.algorithm_version,
                            config_fingerprint=self._t.config_fingerprint(),
                        )
                        rrepo.create_run(run_rec)

                        for rd in recs_domain:
                            existing = rrepo.get_active_by_fingerprint(rd.fingerprint)
                            version = 1
                            if existing is not None:
                                version = existing.version + 1
                                prev_rev = existing.review_status
                                existing.review_status = "superseded"
                                rrepo.add_event(
                                    RecommendationReviewEventRecord(
                                        id=str(uuid.uuid4()),
                                        recommendation_id=existing.id,
                                        event_type="superseded",
                                        from_review_status=prev_rev,
                                        to_review_status="superseded",
                                        eligibility_status=existing.eligibility_status,
                                        notes=f"Superseded by generation run {run_id}.",
                                        occurred_at=now_utc,
                                    )
                                )

                            rec_id = str(uuid.uuid4())
                            new_rec = RecommendationRecord(
                                id=rec_id,
                                generation_run_id=run_id,
                                fingerprint=rd.fingerprint,
                                version=version,
                                category=rd.category,
                                signal_type=rd.signal_type,
                                service_id=rd.service_id,
                                service_name=rd.service_name,
                                service_namespace=rd.service_namespace,
                                target_identifier=rd.target_identifier,
                                title=rd.title,
                                problem_description=rd.problem_description,
                                proposed_optimisation=rd.proposed_optimisation,
                                analysis_run_id=rd.analysis_run_id,
                                related_finding_ids_json=rd.related_finding_ids,
                                cost_snapshot_id=rd.cost_snapshot_id,
                                pricing_snapshot_id=rd.pricing_snapshot_id,
                                health_evaluation_id=rd.health_evaluation_id,
                                supporting_evidence_json=rd.supporting_evidence,
                                observed_quantities_json=rd.observed_quantities,
                                projected_quantities_json=rd.projected_quantities,
                                estimated_financial_impact_json=rd.estimated_financial_impact,
                                currency=rd.currency,
                                diagnostic_risk=rd.diagnostic_risk,
                                risk_reasons_json=rd.risk_reasons,
                                evidence_confidence=rd.evidence_confidence,
                                eligibility_status=rd.eligibility_status,
                                eligibility_reasons_json=rd.eligibility_reasons,
                                review_status="open",
                                priority_tier=rd.priority_tier,
                                priority_score=rd.priority_score,
                                protection_constraints_json=rd.protection_constraints,
                                proposed_action_json=rd.proposed_action.model_dump(mode="json"),
                                explanation_json=rd.explanation.model_dump(mode="json"),
                                freshness_json=rd.freshness,
                                algorithm_version=rd.algorithm_version,
                                config_fingerprint=rd.config_fingerprint,
                                last_evaluated_at=now_utc,
                            )
                            rrepo.create_recommendation(new_rec)
                            rrepo.add_event(
                                RecommendationReviewEventRecord(
                                    id=str(uuid.uuid4()),
                                    recommendation_id=rec_id,
                                    event_type="generated",
                                    from_review_status=None,
                                    to_review_status="open",
                                    eligibility_status=rd.eligibility_status,
                                    notes="; ".join(rd.eligibility_reasons),
                                    occurred_at=now_utc,
                                )
                            )

                        session.commit()
                        session.refresh(run_rec)
                        return _to_run_response(run_rec)
                    except Exception:
                        session.rollback()
                        raise

            return await anyio.to_thread.run_sync(_run)

    async def reevaluate(self, recommendation_id: str) -> RecommendationResponse:
        now_utc = datetime.now(UTC)
        _, health_contract = await self._incident_service.get_summary_and_governor_contract()

        def _run() -> RecommendationResponse:
            with self._session_factory() as session:
                try:
                    rrepo = RecommendationRepository(session)
                    arepo = AnalysisRepository(session)
                    crepo = CostRepository(session)
                    irepo = IncidentRepository(session)

                    rec = rrepo.get_recommendation(recommendation_id)
                    if rec is None:
                        raise NotFoundError(f"Recommendation '{recommendation_id}' not found.")

                    arun = arepo.get_run(rec.analysis_run_id)
                    c_rec = (
                        crepo.get_snapshot(rec.cost_snapshot_id) if rec.cost_snapshot_id else None
                    )
                    latest_eval = irepo.get_latest_evaluation()

                    is_protected = rec.diagnostic_risk == "unacceptable"
                    prot_reasons = rec.risk_reasons_json if is_protected else []
                    svc_health = health_contract.service_health_states.get(rec.service_id)
                    req_src = bool(
                        rec.proposed_action_json.get("requires_source_code_change", False)
                    )

                    elig_status, elig_reasons, freshness = self._engine._eligibility.evaluate(
                        now=now_utc,
                        analysis_completed_at=(arun.completed_at or arun.created_at)
                        if arun
                        else None,
                        cost_created_at=c_rec.created_at if c_rec else None,
                        health_evaluated_at=latest_eval.completed_at if latest_eval else None,
                        service_health_state=svc_health,
                        global_health_state=health_contract.global_health_state,
                        active_incident_count=health_contract.active_incident_count,
                        is_hard_protected=is_protected,
                        protection_reasons=prot_reasons,
                        diagnostic_risk=rec.diagnostic_risk,  # type: ignore[arg-type]
                        requires_source_code_change=req_src,
                    )

                    rec.eligibility_status = elig_status
                    rec.eligibility_reasons_json = elig_reasons
                    rec.freshness_json = freshness
                    rec.health_evaluation_id = latest_eval.id if latest_eval else None
                    rec.last_evaluated_at = now_utc

                    rrepo.add_event(
                        RecommendationReviewEventRecord(
                            id=str(uuid.uuid4()),
                            recommendation_id=rec.id,
                            event_type="reevaluated",
                            from_review_status=rec.review_status,
                            to_review_status=rec.review_status,
                            eligibility_status=elig_status,
                            notes="; ".join(elig_reasons),
                            occurred_at=now_utc,
                        )
                    )
                    session.commit()
                    session.refresh(rec)
                    return _to_rec_response(rec)
                except Exception:
                    session.rollback()
                    raise

        return await anyio.to_thread.run_sync(_run)

    async def review(
        self, recommendation_id: str, req: RecommendationReviewRequest
    ) -> RecommendationResponse:
        def _run() -> RecommendationResponse:
            with self._session_factory() as session:
                rrepo = RecommendationRepository(session)
                rec = rrepo.get_recommendation(recommendation_id)
                if rec is None:
                    raise NotFoundError(f"Recommendation '{recommendation_id}' not found.")
                if rec.review_status in {"superseded", "archived"}:
                    raise InvalidQueryError(
                        "recommendations",
                        f"Cannot review recommendation in '{rec.review_status}' status.",
                    )
                prev = rec.review_status
                rec.review_status = "under_review"
                rec.review_notes = req.review_notes or rec.review_notes
                rrepo.add_event(
                    RecommendationReviewEventRecord(
                        id=str(uuid.uuid4()),
                        recommendation_id=rec.id,
                        event_type="reviewed",
                        from_review_status=prev,
                        to_review_status="under_review",
                        eligibility_status=rec.eligibility_status,
                        notes=req.review_notes or "Marked under review.",
                        occurred_at=datetime.now(UTC),
                    )
                )
                session.commit()
                session.refresh(rec)
                return _to_rec_response(rec)

        return await anyio.to_thread.run_sync(_run)

    async def dismiss(
        self, recommendation_id: str, req: RecommendationDismissRequest
    ) -> RecommendationResponse:
        def _run() -> RecommendationResponse:
            with self._session_factory() as session:
                rrepo = RecommendationRepository(session)
                rec = rrepo.get_recommendation(recommendation_id)
                if rec is None:
                    raise NotFoundError(f"Recommendation '{recommendation_id}' not found.")
                prev = rec.review_status
                rec.review_status = "dismissed"
                rec.dismissal_reason = req.dismissal_reason
                rec.review_notes = req.review_notes or rec.review_notes
                rrepo.add_event(
                    RecommendationReviewEventRecord(
                        id=str(uuid.uuid4()),
                        recommendation_id=rec.id,
                        event_type="dismissed",
                        from_review_status=prev,
                        to_review_status="dismissed",
                        eligibility_status=rec.eligibility_status,
                        notes=req.dismissal_reason,
                        occurred_at=datetime.now(UTC),
                    )
                )
                session.commit()
                session.refresh(rec)
                return _to_rec_response(rec)

        return await anyio.to_thread.run_sync(_run)

    async def list_recommendations(self, **filters: Any) -> RecommendationListResponse:
        def _q() -> RecommendationListResponse:
            with self._session_factory() as session:
                rows, total = RecommendationRepository(session).list_recommendations(**filters)
                return RecommendationListResponse(
                    total=total,
                    limit=filters.get("limit", 50),
                    offset=filters.get("offset", 0),
                    recommendations=[_to_rec_response(r) for r in rows],
                )

        return await anyio.to_thread.run_sync(_q)

    async def get_recommendation(self, recommendation_id: str) -> RecommendationResponse:
        def _q() -> RecommendationResponse:
            with self._session_factory() as session:
                rec = RecommendationRepository(session).get_recommendation(recommendation_id)
                if rec is None:
                    raise NotFoundError(f"Recommendation '{recommendation_id}' not found.")
                return _to_rec_response(rec)

        return await anyio.to_thread.run_sync(_q)

    async def get_evidence(self, recommendation_id: str) -> dict[str, Any]:
        def _q() -> dict[str, Any]:
            with self._session_factory() as session:
                rec = RecommendationRepository(session).get_recommendation(recommendation_id)
                if rec is None:
                    raise NotFoundError(f"Recommendation '{recommendation_id}' not found.")
                return {
                    "recommendation_id": rec.id,
                    "analysis_run_id": rec.analysis_run_id,
                    "related_finding_ids": rec.related_finding_ids_json,
                    "cost_snapshot_id": rec.cost_snapshot_id,
                    "pricing_snapshot_id": rec.pricing_snapshot_id,
                    "health_evaluation_id": rec.health_evaluation_id,
                    "supporting_evidence": rec.supporting_evidence_json,
                    "observed_quantities": rec.observed_quantities_json,
                    "projected_quantities": rec.projected_quantities_json,
                    "estimated_financial_impact": rec.estimated_financial_impact_json,
                    "explanation": rec.explanation_json,
                }

        return await anyio.to_thread.run_sync(_q)

    async def get_history(self, recommendation_id: str) -> list[RecommendationEventResponse]:
        def _q() -> list[RecommendationEventResponse]:
            with self._session_factory() as session:
                rrepo = RecommendationRepository(session)
                if rrepo.get_recommendation(recommendation_id) is None:
                    raise NotFoundError(f"Recommendation '{recommendation_id}' not found.")
                return [
                    RecommendationEventResponse(
                        id=e.id,
                        recommendation_id=e.recommendation_id,
                        event_type=e.event_type,
                        from_review_status=e.from_review_status,
                        to_review_status=e.to_review_status,
                        eligibility_status=e.eligibility_status,
                        notes=e.notes,
                        occurred_at=e.occurred_at,
                    )
                    for e in rrepo.get_history(recommendation_id)
                ]

        return await anyio.to_thread.run_sync(_q)

    async def get_policy_handoff(self, recommendation_id: str) -> PolicyHandoffContract:
        def _q() -> PolicyHandoffContract:
            with self._session_factory() as session:
                rec = RecommendationRepository(session).get_recommendation(recommendation_id)
                if rec is None:
                    raise NotFoundError(f"Recommendation '{recommendation_id}' not found.")
                action = ProposedActionSpec.model_validate(rec.proposed_action_json)
                return PolicyHandoffContract(
                    recommendation_id=rec.id,
                    recommendation_version=rec.version,
                    proposed_action=action,
                    target_scope={
                        "service_id": rec.service_id,
                        "signal_type": rec.signal_type,
                        "target_identifier": rec.target_identifier,
                    },
                    eligibility_status=rec.eligibility_status,  # type: ignore[arg-type]
                    review_status=rec.review_status,  # type: ignore[arg-type]
                    required_protections=rec.protection_constraints_json,
                    diagnostic_risk=rec.diagnostic_risk,  # type: ignore[arg-type]
                    validation_checks=action.validation_checks,
                    expected_impact=rec.estimated_financial_impact_json,
                    evidence_references={
                        "analysis_run_id": rec.analysis_run_id,
                        "related_finding_ids": rec.related_finding_ids_json,
                        "cost_snapshot_id": rec.cost_snapshot_id,
                    },
                    pricing_snapshot_id=rec.pricing_snapshot_id,
                    health_evaluation_id=rec.health_evaluation_id,
                    freshness=rec.freshness_json,
                    rollback_requirements=action.rollback_requirements,
                    generated_at=datetime.now(UTC),
                )

        return await anyio.to_thread.run_sync(_q)

    async def list_runs(self, *, limit: int = 20, offset: int = 0) -> RecommendationRunListResponse:
        def _q() -> RecommendationRunListResponse:
            with self._session_factory() as session:
                rows, total = RecommendationRepository(session).list_runs(
                    limit=limit, offset=offset
                )
                return RecommendationRunListResponse(
                    total=total,
                    limit=limit,
                    offset=offset,
                    runs=[_to_run_response(r) for r in rows],
                )

        return await anyio.to_thread.run_sync(_q)

    async def get_run(self, run_id: str) -> RecommendationRunResponse:
        def _q() -> RecommendationRunResponse:
            with self._session_factory() as session:
                rec = RecommendationRepository(session).get_run(run_id)
                if rec is None:
                    raise NotFoundError(f"Recommendation run '{run_id}' not found.")
                return _to_run_response(rec)

        return await anyio.to_thread.run_sync(_q)

    async def get_summary(self) -> RecommendationSummaryResponse:
        def _q() -> RecommendationSummaryResponse:
            with self._session_factory() as session:
                rrepo = RecommendationRepository(session)
                latest_run = rrepo.get_latest_run()
                rows, total = rrepo.list_recommendations(review_status="open", limit=200, offset=0)
                by_signal: dict[str, int] = {}
                by_risk: dict[str, int] = {}
                elig = def_cnt = blk = man = stale = 0
                top_elig_id: str | None = None
                for r in rows:
                    by_signal[r.signal_type] = by_signal.get(r.signal_type, 0) + 1
                    by_risk[r.diagnostic_risk] = by_risk.get(r.diagnostic_risk, 0) + 1
                    if r.eligibility_status == "eligible_for_review":
                        elig += 1
                        if top_elig_id is None:
                            top_elig_id = r.id
                    elif r.eligibility_status.startswith("deferred_"):
                        def_cnt += 1
                    elif r.eligibility_status.startswith("blocked_"):
                        blk += 1
                    elif r.eligibility_status == "manual_review_required":
                        man += 1
                    elif r.eligibility_status == "stale":
                        stale += 1

                return RecommendationSummaryResponse(
                    total_current=total,
                    eligible_count=elig,
                    deferred_count=def_cnt,
                    blocked_count=blk,
                    manual_review_count=man,
                    stale_count=stale,
                    by_signal=by_signal,
                    by_risk=by_risk,
                    highest_priority_eligible_id=top_elig_id,
                    latest_generation_at=latest_run.created_at if latest_run else None,
                )

        return await anyio.to_thread.run_sync(_q)
