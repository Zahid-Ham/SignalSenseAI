"""Diagnostic risk assessor independent of financial savings."""

from __future__ import annotations

from typing import Any

from app.intelligence.recommendations.models import DiagnosticRiskLevel
from app.intelligence.recommendations.protection_rules import evaluate_hard_protection


class RiskAssessor:
    """Deterministically assesses diagnostic risk and collects risk reasons."""

    def assess(
        self,
        *,
        finding: dict[str, Any],
        service_health_state: str | None,
    ) -> tuple[DiagnosticRiskLevel, list[str], bool, list[str]]:
        """Return (risk_level, risk_reasons, is_hard_protected, protection_reasons)."""
        is_protected, prot_reasons = evaluate_hard_protection(finding)
        reasons: list[str] = []

        if is_protected:
            reasons.extend(prot_reasons)
            return "unacceptable", reasons, True, prot_reasons

        sig = str(finding.get("signal_type") or "")
        cat = str(finding.get("finding_category") or "")
        completeness = str(finding.get("measurement_completeness") or "insufficient")
        evid = finding.get("supporting_evidence") or {}

        if completeness in {"insufficient", "unavailable"}:
            reasons.append(f"Measurement completeness is '{completeness}'.")
            return "unknown", reasons, False, []

        risk_score = 0
        if service_health_state in {"incident", "degraded", "recovering", "unknown", None}:
            risk_score += 2
            reasons.append(
                f"Service health state is '{service_health_state or 'unknown'}'; "
                "reducing observability during instability carries elevated risk."
            )

        if sig == "metrics":
            mname = str(evid.get("metric_name") or "")
            if mname.endswith("_total") or mname.endswith("_bucket"):
                risk_score += 1
                reasons.append(
                    "Removing a dimension from a cumulative counter or histogram risks "
                    "series collisions unless performed via source instrumentation."
                )
        elif sig == "logs":
            if cat == "explicit_demo_noise_log":
                reasons.append("Targeted log template is explicit routine heartbeat noise (INFO).")
            else:
                risk_score += 1
                reasons.append(
                    "Informational log template may carry context; verify no audit dependency."
                )
        elif sig == "traces":
            reasons.append(
                "Trace sampling must be whole-trace so error and slow traces remain 100% retained."
            )

        if completeness == "sampled":
            risk_score += 1
            reasons.append("Underlying waste finding was derived from a bounded sample.")

        level: DiagnosticRiskLevel
        if risk_score >= 3:
            level = "high"
        elif risk_score >= 1:
            level = "medium"
        else:
            level = "low"
        return level, reasons, False, []
