"""Versioned adaptive sampling profile definitions and safety metadata (Command 14)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

GovernorMode = Literal[
    "baseline",
    "healthy_optimised",
    "degraded",
    "incident",
    "recovering",
    "unknown",
    "manual_override",
    "faulted",
]

ProfileKind = Literal[
    "baseline",
    "healthy",
    "incident",
    "recovery",
    "unknown_health",
]


class SamplingProfileSpec(BaseModel):
    """Immutable profile metadata binding a governor mode to a Collector configuration."""

    profile_id: ProfileKind
    version: int = 1
    description: str
    preserves_full_diagnostics: bool
    log_filter_enabled: bool = False
    trace_sampling_enabled: bool = False
    trace_sampling_blocker: str | None = None
    policy_id: str | None = None
    policy_version: int | None = None
    config_hash: str | None = None
    protection_constraints: list[str] = Field(default_factory=list)


def build_default_profile_registry(
    *,
    baseline_hash: str,
    healthy_policy_id: str | None = None,
    healthy_policy_version: int | None = None,
    healthy_config_hash: str | None = None,
) -> dict[ProfileKind, SamplingProfileSpec]:
    """Construct the versioned profile registry anchored to the verified baseline."""
    common_protections = [
        "Operational metrics (demo_http_requests_total, "
        "demo_http_technical_errors_total, histograms) remain unsampled.",
        "WARN, ERROR, audit, and unclassified logs are strictly preserved.",
        "Technical error, slow, and business-decline traces remain preserved.",
    ]
    trace_blocker = (
        "Deferred in otelcol-contrib:0.159.0: span-level ottl_condition "
        "(attributes['fault.mode'] == nil) preserves unknown traces (1/1) but also retains "
        "100% (68/68) of multi-span healthy traces because child HTTP spans omit fault.mode."
    )
    return {
        "baseline": SamplingProfileSpec(
            profile_id="baseline",
            version=1,
            description="Trusted baseline Collector pipeline preserving 100% of telemetry.",
            preserves_full_diagnostics=True,
            log_filter_enabled=False,
            trace_sampling_enabled=False,
            trace_sampling_blocker=trace_blocker,
            config_hash=baseline_hash,
            protection_constraints=common_protections,
        ),
        "healthy": SamplingProfileSpec(
            profile_id="healthy",
            version=1,
            description=(
                "Healthy optimisation profile using the verified synthetic repetitive-log "
                "filter (100% noise log reduction; trace sampling deferred)."
            ),
            preserves_full_diagnostics=False,
            log_filter_enabled=healthy_policy_id is not None and healthy_config_hash is not None,
            trace_sampling_enabled=False,
            trace_sampling_blocker=trace_blocker,
            policy_id=healthy_policy_id,
            policy_version=healthy_policy_version,
            config_hash=healthy_config_hash,
            protection_constraints=common_protections,
        ),
        "incident": SamplingProfileSpec(
            profile_id="incident",
            version=1,
            description="Incident diagnostic visibility profile restoring baseline collection.",
            preserves_full_diagnostics=True,
            log_filter_enabled=False,
            trace_sampling_enabled=False,
            trace_sampling_blocker=trace_blocker,
            config_hash=baseline_hash,
            protection_constraints=common_protections
            + ["Previously dropped telemetry cannot be recovered retroactively."],
        ),
        "recovery": SamplingProfileSpec(
            profile_id="recovery",
            version=1,
            description="Recovery stabilisation profile maintaining full diagnostic visibility.",
            preserves_full_diagnostics=True,
            log_filter_enabled=False,
            trace_sampling_enabled=False,
            trace_sampling_blocker=trace_blocker,
            config_hash=baseline_hash,
            protection_constraints=common_protections,
        ),
        "unknown_health": SamplingProfileSpec(
            profile_id="unknown_health",
            version=1,
            description="Conservative unknown-health profile blocking visibility reductions.",
            preserves_full_diagnostics=True,
            log_filter_enabled=False,
            trace_sampling_enabled=False,
            trace_sampling_blocker=trace_blocker,
            config_hash=baseline_hash,
            protection_constraints=common_protections,
        ),
    }
