"""Incident-aware, fail-safe eligibility and freshness evaluator."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.intelligence.recommendations.models import (
    DiagnosticRiskLevel,
    ExecutionEligibilityStatus,
)
from app.intelligence.recommendations.thresholds import RecommendationThresholds


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


class EligibilityEvaluator:
    """Evaluates whether a recommendation is eligible, deferred, blocked, or stale."""

    def __init__(self, thresholds: RecommendationThresholds) -> None:
        self._t = thresholds

    def evaluate(
        self,
        *,
        now: datetime,
        analysis_completed_at: datetime | None,
        cost_created_at: datetime | None,
        health_evaluated_at: datetime | None,
        service_health_state: str | None,
        global_health_state: str,
        active_incident_count: int,
        is_hard_protected: bool,
        protection_reasons: list[str],
        diagnostic_risk: DiagnosticRiskLevel,
        requires_source_code_change: bool,
    ) -> tuple[ExecutionEligibilityStatus, list[str], dict[str, Any]]:
        now_utc = _ensure_utc(now)
        reasons: list[str] = []

        analysis_age_min = (
            round((now_utc - _ensure_utc(analysis_completed_at)).total_seconds() / 60.0, 2)
            if analysis_completed_at
            else None
        )
        cost_age_min = (
            round((now_utc - _ensure_utc(cost_created_at)).total_seconds() / 60.0, 2)
            if cost_created_at
            else None
        )
        health_age_min = (
            round((now_utc - _ensure_utc(health_evaluated_at)).total_seconds() / 60.0, 2)
            if health_evaluated_at
            else None
        )

        analysis_stale = (
            analysis_age_min is None or analysis_age_min > self._t.max_analysis_age_minutes
        )
        health_stale = health_age_min is None or health_age_min > self._t.max_health_age_minutes
        cost_stale = cost_age_min is not None and cost_age_min > self._t.max_cost_age_minutes

        freshness = {
            "analysis_age_minutes": analysis_age_min,
            "analysis_stale": analysis_stale,
            "cost_age_minutes": cost_age_min,
            "cost_stale": cost_stale,
            "health_age_minutes": health_age_min,
            "health_stale": health_stale,
        }

        # 1) Hard diagnostic protection always blocks execution
        if is_hard_protected or diagnostic_risk == "unacceptable":
            reasons.extend(protection_reasons or ["Blocked by hard diagnostic protection rules."])
            return "blocked_diagnostic_protection", reasons, freshness

        # 2) Stale waste analysis or missing/stale health cannot authorise optimisation
        if analysis_stale:
            reasons.append(
                f"Waste analysis evidence is stale or missing "
                f"(age={analysis_age_min}m > {self._t.max_analysis_age_minutes}m)."
            )
            return "stale", reasons, freshness

        if (
            health_stale
            or service_health_state in {None, "unknown", "initialising"}
            or global_health_state in {"unknown", "initialising"}
        ):
            reasons.append(
                f"Insufficient or stale health evidence (service={service_health_state}, "
                f"global={global_health_state}, age={health_age_min}m)."
            )
            return "blocked_insufficient_health", reasons, freshness

        # 3) Incident-aware blocking and deferral
        if (
            service_health_state == "incident"
            or active_incident_count > 0
            and global_health_state == "incident"
        ):
            reasons.append(
                f"Blocked by active incident (service_state={service_health_state}, "
                f"active_incidents={active_incident_count})."
            )
            return "blocked_active_incident", reasons, freshness

        if service_health_state == "degraded" or global_health_state == "degraded":
            reasons.append("Deferred due to degraded service health.")
            return "deferred_degraded", reasons, freshness

        if service_health_state == "recovering" or global_health_state == "recovering":
            reasons.append("Deferred until sustained incident recovery is confirmed.")
            return "deferred_recovering", reasons, freshness

        # 4) Manual engineering review when source changes or high/unknown risk are involved
        if diagnostic_risk in {"high", "unknown"} or requires_source_code_change:
            reasons.append(
                "Requires manual engineering review (source instrumentation or elevated risk)."
            )
            return "manual_review_required", reasons, freshness

        reasons.append("Service health is healthy and fresh; all protection checks passed.")
        return "eligible_for_review", reasons, freshness
