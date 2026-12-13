"""Deterministic incident and noise directive translation for demo microservices."""

from simulator.config import DEFAULT_LIMITS
from simulator.models import FaultMode, NoiseMode, WorkloadPhase

ALLOWLISTED_FAULT_MODES: frozenset[str] = frozenset(
    {"none", "technical_error", "payment_decline", "slow", "timeout_simulation"}
)
ALLOWLISTED_NOISE_MODES: frozenset[str] = frozenset(
    {"none", "high_cardinality", "repetitive_logs", "all"}
)


def resolve_noise_mode(phase: WorkloadPhase) -> NoiseMode:
    """Translate phase noise flags into the demo service's supported noise_mode."""
    if phase.high_cardinality_noise and phase.repetitive_log_noise:
        return "all"
    if phase.high_cardinality_noise:
        return "high_cardinality"
    if phase.repetitive_log_noise:
        return "repetitive_logs"
    return "none"


def select_fault_directive(
    phase: WorkloadPhase,
    draw: float,
    *,
    max_latency_ms: int = DEFAULT_LIMITS.max_latency_ms,
) -> tuple[FaultMode, int]:
    """Select an allowlisted fault_mode and bounded latency_ms from a [0, 1) random draw."""
    tech_cutoff = phase.technical_error_prob
    decline_cutoff = tech_cutoff + phase.payment_decline_prob
    slow_cutoff = decline_cutoff + phase.slow_prob

    if draw < tech_cutoff:
        return "technical_error", 0
    if draw < decline_cutoff:
        return "payment_decline", 0
    if draw < slow_cutoff:
        clamped_latency = max(0, min(phase.latency_ms, max_latency_ms))
        return "slow", clamped_latency
    return "none", 0


def inject_directives_into_payload(
    payload: dict[str, object] | None,
    *,
    fault_mode: FaultMode,
    latency_ms: int,
    noise_mode: NoiseMode,
) -> dict[str, object] | None:
    """Attach allowlisted fault and noise directives to a POST request payload."""
    if payload is None:
        return None
    if fault_mode not in ALLOWLISTED_FAULT_MODES:
        raise ValueError(f"Unsupported fault_mode: {fault_mode!r}")
    if noise_mode not in ALLOWLISTED_NOISE_MODES:
        raise ValueError(f"Unsupported noise_mode: {noise_mode!r}")
    updated = dict(payload)
    updated["fault_mode"] = fault_mode
    updated["latency_ms"] = latency_ms
    updated["noise_mode"] = noise_mode
    return updated
