"""Bounded-cardinality internal operational metrics for the Budget Governor (Command 14)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class GovernorMetricsCollector:
    """Tracks bounded-cardinality governor operational counters and timings."""

    evaluations_total: int = 0
    last_evaluation_duration_ms: float = 0.0
    current_mode: str = "baseline"
    transition_requests_total: int = 0
    transitions_succeeded_total: int = 0
    transitions_failed_total: int = 0
    last_deployment_duration_seconds: float | None = None
    last_incident_to_restoration_seconds: float | None = None
    last_recovery_to_optimisation_seconds: float | None = None
    blocked_unsafe_transitions_total: int = 0
    budget_exceptions_total: int = 0
    worker_healthy: bool = True
    by_mode_evaluations: dict[str, int] = field(default_factory=dict)

    def record_evaluation(
        self, *, mode: str, duration_ms: float, blocked_count: int, budget_exception: bool
    ) -> None:
        self.evaluations_total += 1
        self.last_evaluation_duration_ms = round(duration_ms, 2)
        self.current_mode = mode
        self.by_mode_evaluations[mode] = self.by_mode_evaluations.get(mode, 0) + 1
        if blocked_count > 0:
            self.blocked_unsafe_transitions_total += 1
        if budget_exception:
            self.budget_exceptions_total += 1

    def snapshot(self) -> dict[str, object]:
        return {
            "evaluations_total": self.evaluations_total,
            "last_evaluation_duration_ms": self.last_evaluation_duration_ms,
            "current_mode": self.current_mode,
            "transition_requests_total": self.transition_requests_total,
            "transitions_succeeded_total": self.transitions_succeeded_total,
            "transitions_failed_total": self.transitions_failed_total,
            "last_deployment_duration_seconds": self.last_deployment_duration_seconds,
            "last_incident_to_restoration_seconds": self.last_incident_to_restoration_seconds,
            "last_recovery_to_optimisation_seconds": self.last_recovery_to_optimisation_seconds,
            "blocked_unsafe_transitions_total": self.blocked_unsafe_transitions_total,
            "budget_exceptions_total": self.budget_exceptions_total,
            "worker_healthy": self.worker_healthy,
            "by_mode_evaluations": dict(self.by_mode_evaluations),
        }
