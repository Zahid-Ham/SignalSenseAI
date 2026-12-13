"""Deployment preflight checks and controlled deployment orchestration (Command 13)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

from app.policies.approval_manager import verify_approval_binding
from app.policies.config_registry import ConfigRegistry, detect_configuration_drift
from app.policies.models import ApprovalBinding, DeploymentPreflightResult, PolicySpec


class DeploymentExecutorProtocol(Protocol):
    """Protocol for isolated or host-side Collector activation & verification."""

    def activate_and_verify(
        self,
        *,
        candidate_yaml_path: str,
        expected_hash: str,
    ) -> tuple[bool, dict[str, Any]]: ...


def evaluate_deployment_preflight(
    *,
    policy: PolicySpec,
    approval: ApprovalBinding | None,
    registry: ConfigRegistry,
    expected_active_hash: str | None,
    runtime_verified: bool,
    health_state: str | None,
    global_health_state: str | None,
    active_incident_count: int,
    health_evaluated_at: datetime | None,
    max_health_age_minutes: int = 10,
    is_rollback: bool = False,
) -> DeploymentPreflightResult:
    """Independently revalidate approval, hashes, drift, lock, and health before deployment."""
    now = datetime.now(UTC)
    reasons: list[str] = []
    warnings: list[str] = []

    if registry.is_locked():
        reasons.append("Another deployment or rollback lock is currently active.")

    drift_status, actual_hash, drift_msg = detect_configuration_drift(
        registry=registry,
        expected_active_hash=expected_active_hash,
        runtime_verified=runtime_verified,
    )
    if drift_status == "drift_detected" and not is_rollback:
        reasons.append(f"Configuration drift detected: {drift_msg}")
    elif drift_status == "runtime_unknown":
        reasons.append(f"Active configuration unreadable: {drift_msg}")

    if not is_rollback:
        if policy.status not in {"approved", "applying"}:
            reasons.append(f"Policy status must be 'approved' (current={policy.status!r}).")
        ok_app, app_msg = verify_approval_binding(policy=policy, approval=approval, now=now)
        if not ok_app:
            reasons.append(app_msg)
        if policy.risk_assessment in {"unacceptable", "unknown"}:
            reasons.append(f"Diagnostic risk {policy.risk_assessment!r} prohibits deployment.")

        if policy.category != "baseline_preservation":
            if health_evaluated_at is None:
                reasons.append("No recent service health evaluation available.")
            else:
                eval_utc = (
                    health_evaluated_at.replace(tzinfo=UTC)
                    if health_evaluated_at.tzinfo is None
                    else health_evaluated_at.astimezone(UTC)
                )
                age_min = (now - eval_utc).total_seconds() / 60.0
                if age_min > max_health_age_minutes:
                    reasons.append(
                        f"Service health evidence is stale "
                        f"({age_min:.1f}m > {max_health_age_minutes}m)."
                    )
            if health_state != "healthy" or global_health_state in {
                "unknown",
                "initialising",
                "incident",
                "degraded",
                "recovering",
            }:
                reasons.append(
                    f"Health prerequisites not met "
                    f"(service={health_state}, global={global_health_state})."
                )
            if active_incident_count > 0:
                reasons.append(
                    f"Active incidents ({active_incident_count}) "
                    "block visibility-reducing deployment."
                )

    return DeploymentPreflightResult(
        passed=len(reasons) == 0,
        reasons=reasons,
        warnings=warnings,
        active_config_hash=actual_hash,
        expected_baseline_hash=registry.get_baseline_hash(),
        drift_status=drift_status,
        health_state=health_state,
        checked_at=now,
    )
