"""Deterministic, explainable optimisation recommendation engine."""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from app.intelligence.anomaly_detection.models import GovernorHealthContract
from app.intelligence.cost_estimation.models import CostSnapshotDomain
from app.intelligence.cost_estimation.pricing_engine import PricingProfileSpec
from app.intelligence.recommendations.action_builder import build_proposed_action
from app.intelligence.recommendations.eligibility_evaluator import EligibilityEvaluator
from app.intelligence.recommendations.explanation_engine import build_explanation
from app.intelligence.recommendations.impact_estimator import ImpactEstimator
from app.intelligence.recommendations.models import RecommendationDomain
from app.intelligence.recommendations.priority_ranker import rank_recommendation
from app.intelligence.recommendations.risk_assessor import RiskAssessor
from app.intelligence.recommendations.thresholds import RecommendationThresholds


def compute_recommendation_fingerprint(
    *,
    service_id: str,
    signal_type: str,
    category: str,
    target_identifier: str,
    action_type: str,
) -> str:
    """Return a stable SHA-256 fingerprint preventing duplicate active recommendations."""
    raw = f"{service_id}|{signal_type}|{category}|{target_identifier}|{action_type}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _map_category(finding_category: str, signal_type: str) -> str:
    mapping = {
        "potentially_unbounded_dimension": "high_cardinality_dimension_reduction",
        "high_cardinality_label": "high_cardinality_dimension_reduction",
        "excessive_observed_series_count": "metric_series_aggregation",
        "unusual_series_growth": "metric_series_growth_review",
        "protected_high_cardinality_dimension": "protected_metric_dimension",
        "explicit_demo_noise_log": "repetitive_noise_log_reduction",
        "repetitive_low_value_log_pattern": "repetitive_informational_log_reduction",
        "protected_repetitive_diagnostic_log": "protected_diagnostic_log",
        "repetitive_healthy_trace_group": "healthy_trace_tail_sampling",
    }
    if finding_category in mapping:
        return mapping[finding_category]
    if finding_category.startswith("protected_"):
        return f"protected_{signal_type}_telemetry"
    return finding_category


class RecommendationEngine:
    """Combines waste, cost, protection, and health intelligence into recommendations."""

    def __init__(self, thresholds: RecommendationThresholds | None = None) -> None:
        self._t = thresholds or RecommendationThresholds()
        self._impact = ImpactEstimator(self._t)
        self._risk = RiskAssessor()
        self._eligibility = EligibilityEvaluator(self._t)

    def generate(
        self,
        *,
        now: datetime,
        analysis_run_id: str,
        analysis_completed_at: datetime | None,
        findings: list[dict[str, Any]],
        cost_snapshot: CostSnapshotDomain | None,
        cost_snapshot_id: str | None,
        pricing: PricingProfileSpec | None,
        pricing_snapshot_id: str | None,
        cost_created_at: datetime | None,
        health_contract: GovernorHealthContract,
        health_evaluation_id: str | None,
        health_evaluated_at: datetime | None,
    ) -> list[RecommendationDomain]:
        """Generate deduplicated, ranked recommendations from persisted findings."""
        cfg_fp = self._t.config_fingerprint()
        by_fp: dict[str, RecommendationDomain] = {}

        for f in findings[: self._t.max_recommendations_per_run]:
            svc_id = str(f.get("service_id") or "")
            sig = str(f.get("signal_type") or "metrics")
            svc_health = health_contract.service_health_states.get(svc_id)

            risk_level, risk_reasons, is_protected, prot_reasons = self._risk.assess(
                finding=f, service_health_state=svc_health
            )
            observed, projected, financial = self._impact.estimate_for_finding(
                finding=f,
                cost_snapshot=cost_snapshot,
                pricing=pricing,
                is_protected=is_protected,
            )
            action = build_proposed_action(finding=f, projected_quantities=projected)

            elig_status, elig_reasons, freshness = self._eligibility.evaluate(
                now=now,
                analysis_completed_at=analysis_completed_at,
                cost_created_at=cost_created_at,
                health_evaluated_at=health_evaluated_at,
                service_health_state=svc_health,
                global_health_state=health_contract.global_health_state,
                active_incident_count=health_contract.active_incident_count,
                is_hard_protected=is_protected,
                protection_reasons=prot_reasons,
                diagnostic_risk=risk_level,
                requires_source_code_change=action.requires_source_code_change,
            )

            base_sav = (
                float(financial["base_monthly_savings"])
                if financial.get("available") and financial.get("base_monthly_savings") is not None
                else None
            )
            conf = str(f.get("confidence") or "low")
            if conf not in {"low", "medium", "high"}:
                conf = "low"

            prio_tier, prio_score = rank_recommendation(
                eligibility_status=elig_status,
                diagnostic_risk=risk_level,
                evidence_confidence=conf,
                base_monthly_savings=base_sav,
            )
            explanation = build_explanation(
                finding=f,
                observed=observed,
                projected=projected,
                financial=financial,
                diagnostic_risk=risk_level,
                risk_reasons=risk_reasons,
                eligibility_status=elig_status,
                eligibility_reasons=elig_reasons,
                action=action,
            )

            rec_cat = _map_category(str(f.get("finding_category") or ""), sig)
            fp = compute_recommendation_fingerprint(
                service_id=svc_id,
                signal_type=sig,
                category=rec_cat,
                target_identifier=str(f.get("target_identifier") or ""),
                action_type=action.action_type,
            )
            rec = RecommendationDomain(
                fingerprint=fp,
                category=rec_cat,
                signal_type=sig,  # type: ignore[arg-type]
                service_id=svc_id,
                service_name=str(f.get("service_name") or svc_id.split("/")[-1]),
                service_namespace=str(f.get("service_namespace") or "default"),
                target_identifier=str(f.get("target_identifier") or ""),
                title=str(f.get("title") or rec_cat),
                problem_description=str(f.get("explanation") or ""),
                proposed_optimisation=str(
                    f.get("potential_optimisation")
                    or "Protected telemetry; no optimisation proposed."
                ),
                analysis_run_id=analysis_run_id,
                related_finding_ids=[str(f.get("id") or "")],
                cost_snapshot_id=cost_snapshot_id,
                pricing_snapshot_id=pricing_snapshot_id,
                health_evaluation_id=health_evaluation_id,
                supporting_evidence=f.get("supporting_evidence") or {},
                observed_quantities=observed,
                projected_quantities=projected,
                estimated_financial_impact=financial,
                currency=financial.get("currency"),
                diagnostic_risk=risk_level,
                risk_reasons=risk_reasons,
                evidence_confidence=conf,  # type: ignore[arg-type]
                eligibility_status=elig_status,
                eligibility_reasons=elig_reasons,
                priority_tier=prio_tier,
                priority_score=prio_score,
                protection_constraints=action.required_protections,
                proposed_action=action,
                explanation=explanation,
                freshness=freshness,
                algorithm_version=self._t.algorithm_version,
                config_fingerprint=cfg_fp,
            )
            if fp not in by_fp:
                by_fp[fp] = rec

        return sorted(
            by_fp.values(),
            key=lambda r: (
                0 if r.eligibility_status == "eligible_for_review" else 1,
                -r.priority_score,
                r.fingerprint,
            ),
        )
