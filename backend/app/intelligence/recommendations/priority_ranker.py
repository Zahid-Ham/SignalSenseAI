"""Deterministic, safety-first priority ranking for recommendations."""

from __future__ import annotations

from app.intelligence.recommendations.models import (
    DiagnosticRiskLevel,
    ExecutionEligibilityStatus,
    PriorityTier,
)

_RISK_PENALTY: dict[DiagnosticRiskLevel, float] = {
    "low": 0.0,
    "medium": 10.0,
    "high": 25.0,
    "unknown": 30.0,
    "unacceptable": 100.0,
}

_CONF_BONUS: dict[str, float] = {
    "high": 15.0,
    "medium": 8.0,
    "low": 0.0,
}


def rank_recommendation(
    *,
    eligibility_status: ExecutionEligibilityStatus,
    diagnostic_risk: DiagnosticRiskLevel,
    evidence_confidence: str,
    base_monthly_savings: float | None,
) -> tuple[PriorityTier, float]:
    """Compute deterministic (priority_tier, priority_score); safety precedes savings."""
    if eligibility_status != "eligible_for_review":
        # Non-executable items never outrank eligible items in an execution queue
        raw = min(40.0, float(base_monthly_savings or 0.0))
        return "deferred_or_blocked", round(max(0.0, raw - _RISK_PENALTY[diagnostic_risk]), 2)

    savings_component = min(60.0, float(base_monthly_savings or 0.0) * 1.5)
    score = max(
        0.0,
        min(
            100.0,
            25.0
            + savings_component
            + _CONF_BONUS.get(evidence_confidence, 0.0)
            - _RISK_PENALTY[diagnostic_risk],
        ),
    )
    if score >= 70.0:
        tier: PriorityTier = "high"
    elif score >= 45.0:
        tier = "medium"
    else:
        tier = "low"
    return tier, round(score, 2)
