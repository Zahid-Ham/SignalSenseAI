"""Deterministic Incident-Aware Telemetry Budget Governor decision engine (Command 14)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.intelligence.adaptive_sampling.sampling_profiles import (
    GovernorMode,
    ProfileKind,
    SamplingProfileSpec,
)
from app.intelligence.budget_governor.budget_manager import BudgetEvaluation
from app.intelligence.budget_governor.config import GovernorConfig
from app.intelligence.budget_governor.health_state_manager import GovernorHealthAssessment
from app.intelligence.budget_governor.incident_mode_controller import (
    HysteresisState,
    check_optimisation_gates,
)


class StandingAuthorisationSpec(BaseModel):
    """Bound standing authorisation for an immutable profile transition."""

    authorisation_id: str
    profile_id: ProfileKind
    policy_id: str | None = None
    policy_version: int | None = None
    config_hash: str
    allowed_directions: list[str]
    authorised_by: str
    expires_at: datetime


class GovernorDecision(BaseModel):
    """Explainable output of one Budget Governor evaluation."""

    decision_id: str
    evaluated_at: datetime
    previous_mode: GovernorMode
    desired_mode: GovernorMode
    current_active_profile: ProfileKind
    requested_profile: ProfileKind
    decision_reason: str
    supporting_evidence: dict[str, Any] = Field(default_factory=dict)
    financial_context: dict[str, Any] = Field(default_factory=dict)
    safety_constraints: list[str] = Field(default_factory=list)
    blocking_conditions: list[str] = Field(default_factory=list)
    deployment_required: bool = False
    deployment_authorised: bool = False
    algorithm_version: str = "1.0.0"


class BudgetGovernorEngine:
    """Pure, deterministic decision engine enforcing Section 9 safety precedence."""

    def evaluate(
        self,
        *,
        now: datetime,
        config: GovernorConfig,
        previous_mode: GovernorMode,
        verified_active_profile: ProfileKind,
        active_config_hash: str | None,
        drift_status: str,
        deployment_lock_active: bool,
        health: GovernorHealthAssessment,
        budget: BudgetEvaluation,
        hysteresis: HysteresisState,
        profiles: dict[ProfileKind, SamplingProfileSpec],
        authorisations: dict[ProfileKind, StandingAuthorisationSpec],
        manual_override_profile: ProfileKind | None = None,
        manual_override_reason: str | None = None,
    ) -> GovernorDecision:
        blocking: list[str] = []
        safety_constraints: list[str] = [
            "Operational metrics and critical diagnostic signals remain unsampled.",
            "Budget pressure can never override active diagnostic visibility requirements.",
        ]

        # 1. Configuration integrity & deployment safety
        if drift_status == "drift_detected":
            blocking.append("Configuration drift detected; manual reconciliation required.")
        if deployment_lock_active:
            blocking.append("Exclusive deployment lock is currently active.")

        # 2 & 3. Active incidents and degraded health (highest priority diagnostic restoration)
        if health.aggregated_state in {"incident", "degraded"}:
            desired_mode: GovernorMode = (
                "incident" if health.aggregated_state == "incident" else "degraded"
            )
            requested_profile: ProfileKind = "incident"
            reason = (
                f"Observed {health.aggregated_state} health "
                f"(active_incidents={health.active_incident_count}); "
                "prioritising full diagnostic visibility."
            )
        # 4. Unknown or stale health
        elif health.aggregated_state == "unknown" or health.is_stale:
            desired_mode = "unknown"
            requested_profile = "unknown_health"
            reason = (
                "Health is unknown or stale; blocking visibility-reducing changes and "
                "preferring full diagnostic visibility."
            )
            blocking.append("Unknown or stale health blocks visibility-reducing optimisation.")
        # 5. Sustained recovery
        elif health.aggregated_state == "recovering":
            desired_mode = "recovering"
            requested_profile = "recovery"
            reason = (
                "Service recovery in progress; maintaining diagnostic visibility until "
                "stabilisation completes."
            )
            blocking.append("Recovery stabilisation in progress.")
        # 6. Explicit operator controls (disabled / manual_override)
        elif config.control_mode == "disabled":
            desired_mode = (
                "baseline" if config.disable_behavior == "restore_baseline" else previous_mode
            )
            requested_profile = (
                "baseline"
                if config.disable_behavior == "restore_baseline"
                else verified_active_profile
            )
            reason = f"Governor is disabled (disable_behavior={config.disable_behavior})."
        elif config.control_mode == "manual_override" and manual_override_profile is not None:
            desired_mode = "manual_override"
            requested_profile = manual_override_profile
            reason = f"Manual override active: {manual_override_reason or 'operator request'}."
        # 7. Healthy operation -> evaluate optimisation profile + hysteresis + authorisation
        else:
            healthy_prof = profiles["healthy"]
            gates_ok, gate_reasons = check_optimisation_gates(
                state=hysteresis, config=config, now=now
            )
            if not healthy_prof.log_filter_enabled or not healthy_prof.config_hash:
                desired_mode = "baseline"
                requested_profile = "baseline"
                reason = (
                    "No preapproved healthy optimisation profile available; staying on baseline."
                )
                blocking.append("No verified preapproved healthy optimisation profile.")
            elif not gates_ok:
                desired_mode = "recovering" if verified_active_profile == "recovery" else "baseline"
                requested_profile = verified_active_profile
                reason = "Healthy state observed, awaiting hysteresis/cooldown stabilisation."
                blocking.extend(gate_reasons)
            else:
                desired_mode = "healthy_optimised"
                requested_profile = "healthy"
                reason = (
                    "Services healthy, hysteresis satisfied, and verified log-filter profile "
                    "available for healthy optimisation."
                )

        # Determine whether deployment is required and authorised
        target_prof = profiles[requested_profile]
        target_hash = target_prof.config_hash
        already_active = (
            verified_active_profile == requested_profile
            and target_hash is not None
            and active_config_hash == target_hash
        )
        # Treat baseline/incident/recovery/unknown_health as sharing the trusted baseline hash
        if (
            target_prof.preserves_full_diagnostics
            and profiles[verified_active_profile].preserves_full_diagnostics
            and active_config_hash == profiles["baseline"].config_hash
        ):
            already_active = True

        deployment_required = (
            not already_active
            and drift_status != "drift_detected"
            and not deployment_lock_active
            and target_hash is not None
        )

        # Check standing authorisation & control mode
        auth = authorisations.get(requested_profile)
        auth_ok = False
        if auth is not None and target_hash is not None and auth.config_hash == target_hash:
            exp_utc = (
                auth.expires_at.replace(tzinfo=UTC)
                if auth.expires_at.tzinfo is None
                else auth.expires_at.astimezone(UTC)
            )
            now_cmp = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
            if now_cmp <= exp_utc:
                auth_ok = True
            else:
                blocking.append(f"Standing authorisation for {requested_profile!r} has expired.")
        elif deployment_required:
            blocking.append(f"No valid standing authorisation for profile {requested_profile!r}.")

        # Urgent diagnostic restoration can use standing authorisation even in automatic mode
        deployment_authorised = (
            deployment_required
            and auth_ok
            and config.control_mode in {"automatic", "manual_override"}
        )
        if deployment_required and config.control_mode == "advisory":
            blocking.append("Advisory mode: decision recorded without Collector mutation.")

        return GovernorDecision(
            decision_id=str(uuid.uuid4()),
            evaluated_at=now,
            previous_mode=previous_mode,
            desired_mode=desired_mode,
            current_active_profile=verified_active_profile,
            requested_profile=requested_profile,
            decision_reason=reason,
            supporting_evidence={
                "health": health.model_dump(mode="json"),
                "hysteresis": hysteresis.model_dump(mode="json"),
                "drift_status": drift_status,
            },
            financial_context=budget.model_dump(mode="json"),
            safety_constraints=safety_constraints,
            blocking_conditions=blocking,
            deployment_required=deployment_required,
            deployment_authorised=deployment_authorised,
            algorithm_version=config.algorithm_version,
        )
