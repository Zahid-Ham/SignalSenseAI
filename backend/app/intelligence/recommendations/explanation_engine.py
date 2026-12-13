"""Deterministic explanation engine answering 12 structured questions from evidence."""

from __future__ import annotations

from typing import Any

from app.intelligence.recommendations.models import (
    DiagnosticRiskLevel,
    ExecutionEligibilityStatus,
    ExplanationSections,
    ProposedActionSpec,
)


def build_explanation(
    *,
    finding: dict[str, Any],
    observed: dict[str, Any],
    projected: dict[str, Any],
    financial: dict[str, Any],
    diagnostic_risk: DiagnosticRiskLevel,
    risk_reasons: list[str],
    eligibility_status: ExecutionEligibilityStatus,
    eligibility_reasons: list[str],
    action: ProposedActionSpec,
) -> ExplanationSections:
    """Generate a deterministic, evidence-backed explanation without LLM fabrication."""
    svc = str(finding.get("service_id") or "")
    sig = str(finding.get("signal_type") or "")
    title = str(finding.get("title") or "")
    finding_expl = str(finding.get("explanation") or "")

    if financial.get("available"):
        fin_str = (
            f"Estimated {financial['currency']} {financial['base_monthly_savings']}/month "
            f"(conservative {financial['conservative_monthly_savings']}, "
            f"optimistic {financial['optimistic_monthly_savings']}) on illustrative baseline "
            f"{financial['baseline_monthly_cost']}/month."
        )
        assumptions = [
            f"Pricing profile: {financial.get('pricing_profile_name')} "
            f"v{financial.get('pricing_version')} "
            f"(illustrative={financial.get('is_illustrative')}).",
            f"Projection duration: {financial.get('projection_duration_days')} days.",
        ]
    else:
        fin_str = (
            f"Financial impact unavailable ({financial.get('reason', 'no compatible snapshot')})."
        )
        assumptions = ["Technical evidence evaluated independently without financial projection."]

    proj_str = (
        ", ".join(f"{k}={v}" for k, v in projected.items())
        if projected
        else "No telemetry reduction projected."
    )

    return ExplanationSections(
        summary=f"{title} [{eligibility_status}, risk={diagnostic_risk}]",
        observed=finding_expl or f"Observed {sig} telemetry measurements: {observed}.",
        inefficiency_reason=str(finding.get("finding_category") or "telemetry_waste"),
        affected_scope=f"Service '{svc}', signal '{sig}', target '{action.target_identifier}'.",
        proposed_change=(
            f"Proposed action '{action.action_type}' with parameters {action.proposed_parameter}."
        ),
        projected_reduction=proj_str,
        financial_estimate=fin_str,
        assumptions=assumptions,
        diagnostic_risks=risk_reasons or [f"Assessed diagnostic risk level: {diagnostic_risk}."],
        preserved_telemetry=action.required_protections,
        eligibility_reason="; ".join(eligibility_reasons),
        validation_steps=action.validation_checks,
        rollback_guidance="; ".join(action.rollback_requirements),
    )
