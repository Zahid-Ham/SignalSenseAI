"""Deterministic incident lifecycle state machine with hysteresis and cooldown."""

from __future__ import annotations

from datetime import UTC, datetime

from app.intelligence.anomaly_detection.models import IncidentLifecycleState, IncidentSeverity
from app.intelligence.anomaly_detection.thresholds import IncidentDetectionThresholds

ALLOWED_TRANSITIONS: dict[IncidentLifecycleState, frozenset[IncidentLifecycleState]] = {
    "pending": frozenset({"pending", "active", "resolved"}),
    "active": frozenset({"active", "recovering", "resolved"}),
    "recovering": frozenset({"recovering", "active", "resolved"}),
    "resolved": frozenset({"resolved"}),
}


class IncidentStateMachine:
    """Validates and computes deterministic incident lifecycle transitions."""

    def __init__(self, thresholds: IncidentDetectionThresholds) -> None:
        self._t = thresholds

    @staticmethod
    def validate_transition(
        current: IncidentLifecycleState, target: IncidentLifecycleState
    ) -> None:
        if target not in ALLOWED_TRANSITIONS[current]:
            raise ValueError(f"Invalid incident transition: {current} -> {target}")

    def evaluate_abnormal_observation(
        self,
        *,
        current_state: IncidentLifecycleState,
        consecutive_abnormal: int,
        incoming_severity: IncidentSeverity,
        sample_count: float,
    ) -> tuple[IncidentLifecycleState, str]:
        """Compute next state when a technical anomaly is observed."""
        new_abnormal = consecutive_abnormal + 1
        immediate_critical = (
            incoming_severity == "critical" and sample_count >= self._t.min_request_count * 2
        )

        if current_state == "pending":
            if new_abnormal >= self._t.min_consecutive_abnormal_for_incident or immediate_critical:
                reason = (
                    "Immediate critical threshold exceeded with sufficient traffic."
                    if immediate_critical
                    else f"Confirmed after {new_abnormal} consecutive abnormal observations."
                )
                return "active", reason
            return (
                "pending",
                f"Abnormal observation {new_abnormal}/"
                f"{self._t.min_consecutive_abnormal_for_incident}.",
            )

        if current_state == "recovering":
            return "active", "Recovery interrupted by renewed abnormal observation."

        return "active", "Ongoing active incident observation."

    def evaluate_healthy_observation(
        self,
        *,
        current_state: IncidentLifecycleState,
        consecutive_healthy: int,
        recovery_started_at: datetime | None,
        now: datetime,
    ) -> tuple[IncidentLifecycleState, str]:
        """Compute next state when a valid healthy recovery observation occurs."""
        new_healthy = consecutive_healthy + 1

        if current_state == "pending":
            return "resolved", "Pending anomaly cleared before incident confirmation."

        if current_state == "active":
            return "recovering", f"Entered recovering state (healthy observation {new_healthy})."

        if current_state == "recovering":
            if recovery_started_at is not None:
                ref = (
                    recovery_started_at.replace(tzinfo=UTC)
                    if recovery_started_at.tzinfo is None
                    else recovery_started_at
                )
                now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now
                hold_elapsed = (now_utc - ref).total_seconds()
            else:
                hold_elapsed = 0.0
            if (
                new_healthy >= self._t.min_consecutive_healthy_for_recovery
                and hold_elapsed >= self._t.recovery_hold_seconds
            ):
                return (
                    "resolved",
                    f"Sustained recovery confirmed ({new_healthy} healthy observations, "
                    f"{hold_elapsed:.0f}s hold).",
                )
            return (
                "recovering",
                f"Recovery in progress ({new_healthy}/"
                f"{self._t.min_consecutive_healthy_for_recovery} healthy observations, "
                f"{hold_elapsed:.0f}s/{self._t.recovery_hold_seconds}s hold).",
            )

        return "resolved", "Already resolved."
