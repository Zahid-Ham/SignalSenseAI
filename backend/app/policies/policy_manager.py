"""Recommendation-to-policy conversion and baseline policy helpers (Command 13)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from app.intelligence.recommendations.models import PolicyHandoffContract
from app.policies.models import (
    DEPLOYABLE_ACTION_TYPES,
    LogFilterParams,
    PolicyConfigParams,
    PolicySpec,
    TraceSamplingParams,
)


def _short_service_name(canonical_service_id: str) -> str:
    """Extract OTEL service.name from canonical '<namespace>/<service>' or '<service>'."""
    if "/" in canonical_service_id:
        return canonical_service_id.split("/", 1)[1].strip()
    return canonical_service_id.strip()


def convert_handoff_to_policy_draft(
    *,
    handoff: PolicyHandoffContract,
    baseline_config_hash: str,
    custom_name: str | None = None,
    healthy_sampling_percentage: float | None = None,
) -> PolicySpec:
    """Convert an eligible PolicyHandoffContract into a draft PolicySpec.

    Rejects protected, stale, source-code-only, or unsupported recommendations.
    Creating a policy draft never implies approval or deployment.
    """
    if handoff.eligibility_status == "blocked_diagnostic_protection":
        raise ValueError("Cannot convert protected recommendation into an executable policy.")
    if handoff.eligibility_status == "stale":
        raise ValueError("Cannot convert stale recommendation; run fresh analysis first.")
    if handoff.diagnostic_risk in {"unacceptable", "unknown"}:
        raise ValueError(
            f"Cannot convert recommendation with diagnostic_risk={handoff.diagnostic_risk!r}."
        )
    if (handoff.freshness or {}).get("analysis_stale") is True:
        raise ValueError("Recommendation analysis evidence is stale.")

    action = handoff.proposed_action
    if action.requires_source_code_change or not action.supports_collector_policy:
        raise ValueError(
            f"Action {action.action_type!r} requires source-code instrumentation changes and is "
            "non-deployable through the OpenTelemetry Collector."
        )
    if action.action_type not in DEPLOYABLE_ACTION_TYPES:
        raise ValueError(
            f"Action {action.action_type!r} is not on the supported Collector policy allowlist."
        )

    service_id = action.target_service or handoff.target_scope.get("service_id", "")
    short_service = _short_service_name(service_id)
    now = datetime.now(UTC)

    if action.action_type == "apply_collector_log_filter":
        category = "repetitive_log_filter"
        signal = "logs"
        params = PolicyConfigParams(
            category=category,
            log_filter=LogFilterParams(target_service_name=short_service),
        )
        default_name = f"Synthetic Noise Log Filter — {short_service}"
        description = (
            "Drops 100% of positively identified synthetic INFO repetitive logs "
            f"(demo_noise_repetitive_log) for {service_id} while preserving "
            "WARN/ERROR/audit/unclassified logs."
        )
    elif action.action_type == "apply_collector_tail_sampling_policy":
        category = "healthy_trace_tail_sampling"
        signal = "traces"
        pct = healthy_sampling_percentage
        if pct is None:
            raw_frac = float(action.parameters.get("healthy_retention_fraction", 0.25))
            pct = max(5.0, min(100.0, round(raw_frac * 100.0, 2)))
        params = PolicyConfigParams(
            category=category,
            trace_sampling=TraceSamplingParams(
                target_service_name=short_service,
                healthy_sampling_percentage=pct,
            ),
        )
        default_name = f"Healthy Trace Tail Sampling ({pct:.0f}%) — {short_service}"
        description = (
            f"Tail-samples healthy traces for {service_id} at {pct:.1f}% while preserving "
            "ERROR status, fault.mode, business declines, slow traces (>=500ms), "
            "and other services."
        )
    else:
        raise ValueError(f"Unsupported Collector action mapping: {action.action_type!r}")

    return PolicySpec(
        policy_id=str(uuid.uuid4()),
        version=1,
        name=(custom_name or default_name)[:160],
        description=description,
        category=category,
        signal=signal,
        target_service=service_id,
        target_operation=handoff.target_scope.get("target_identifier"),
        recommendation_id=handoff.recommendation_id,
        recommendation_version=handoff.recommendation_version,
        evidence_references=handoff.evidence_references,
        proposed_action=action.model_dump(mode="json"),
        parameters=params,
        protection_constraints=list(handoff.required_protections)
        + ["Operational metrics and critical diagnostic signals must remain unsampled."],
        risk_assessment=handoff.diagnostic_risk,
        estimated_impact=handoff.expected_impact,
        financial_assumptions={
            "pricing_snapshot_id": handoff.pricing_snapshot_id,
            "note": (
                "Log filter drops 100% of matching synthetic heartbeat template records; "
                "trace tail sampling reduces exported/stored spans, not upstream ingestion."
            ),
        },
        required_health_conditions={
            "require_healthy_service": True,
            "block_on_active_incident": True,
            "block_on_unknown_or_stale_health": True,
            "max_health_age_minutes": 10,
        },
        validation_requirements=list(handoff.validation_checks)
        + ["official_collector_validate", "diagnostic_protection_check"],
        approval_requirements=[
            "explicit_operator_approval",
            "candidate_hash_binding",
            "unexpired_validation",
        ],
        config_hash=None,
        baseline_config_hash=baseline_config_hash,
        status="draft",
        created_at=now,
        updated_at=now,
        rollback_requirements=list(handoff.rollback_requirements)
        + ["last_known_good_backup_verified", "post_rollback_telemetry_verification"],
    )


def create_custom_policy_draft(
    *,
    name: str,
    description: str,
    target_service: str,
    params: PolicyConfigParams,
    baseline_config_hash: str,
    risk_assessment: str = "low",
    evidence_references: dict[str, Any] | None = None,
) -> PolicySpec:
    """Create a typed policy draft from explicit allowlisted parameters."""
    signal_map = {
        "baseline_preservation": "multi",
        "repetitive_log_filter": "logs",
        "healthy_trace_tail_sampling": "traces",
        "error_trace_preservation": "traces",
        "slow_trace_preservation": "traces",
        "combined_log_and_trace": "multi",
    }
    now = datetime.now(UTC)
    return PolicySpec(
        policy_id=str(uuid.uuid4()),
        version=1,
        name=name.strip(),
        description=description.strip(),
        category=params.category,
        signal=signal_map[params.category],  # type: ignore[arg-type]
        target_service=target_service.strip(),
        evidence_references=evidence_references or {},
        proposed_action={
            "action_type": (
                "apply_collector_log_filter"
                if params.category == "repetitive_log_filter"
                else "apply_collector_tail_sampling_policy"
                if "trace" in params.category
                else "baseline_preservation"
            ),
            "requires_source_code_change": False,
            "collector_policy_candidate": True,
        },
        parameters=params,
        protection_constraints=[
            "Preserve operational metrics (demo_http_requests_total, "
            "demo_http_technical_errors_total, histograms).",
            "Preserve WARN/ERROR/audit logs and error/slow/business-decline traces.",
        ],
        risk_assessment=risk_assessment,  # type: ignore[arg-type]
        required_health_conditions={
            "require_healthy_service": params.category != "baseline_preservation",
            "block_on_active_incident": params.category != "baseline_preservation",
            "block_on_unknown_or_stale_health": params.category != "baseline_preservation",
        },
        validation_requirements=["official_collector_validate", "diagnostic_protection_check"],
        approval_requirements=["explicit_operator_approval", "candidate_hash_binding"],
        baseline_config_hash=baseline_config_hash,
        status="draft",
        created_at=now,
        updated_at=now,
        rollback_requirements=[
            "last_known_good_backup_verified",
            "post_rollback_telemetry_verification",
        ],
    )
