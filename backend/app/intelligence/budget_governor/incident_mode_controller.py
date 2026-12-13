"""Hysteresis, recovery stabilisation, and transition cooldown controller (Command 14)."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.intelligence.budget_governor.config import GovernorConfig


class HysteresisState(BaseModel):
    """Persistent hysteresis & cooldown tracking across governor evaluations."""

    consecutive_healthy_count: int = 0
    last_healthy_evaluation_id: str | None = None
    healthy_since: datetime | None = None
    recovery_stabilisation_started_at: datetime | None = None
    last_optimisation_transition_at: datetime | None = None
    last_restoration_transition_at: datetime | None = None
    last_failure_at: datetime | None = None
    recent_auto_transition_timestamps: list[datetime] = Field(default_factory=list)


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def update_hysteresis_state(
    *,
    state: HysteresisState,
    health_state: str,
    health_evaluation_id: str | None,
    now: datetime,
) -> HysteresisState:
    """Update hysteresis counters using only independent health evaluations."""
    now_utc = _utc(now)
    updated = state.model_copy(deep=True)
    if health_state == "healthy":
        # Only count independent observation evaluations (avoid flapping on repeated polls)
        is_new_obs = (
            health_evaluation_id is None
            or health_evaluation_id != updated.last_healthy_evaluation_id
        )
        if is_new_obs:
            updated.consecutive_healthy_count += 1
            updated.last_healthy_evaluation_id = health_evaluation_id
        if updated.healthy_since is None:
            updated.healthy_since = now_utc
        if updated.recovery_stabilisation_started_at is None:
            updated.recovery_stabilisation_started_at = now_utc
    else:
        # Incident, degraded, recovering, or unknown resets healthy streaks
        updated.consecutive_healthy_count = 0
        updated.healthy_since = None
        if health_state == "recovering":
            if updated.recovery_stabilisation_started_at is None:
                updated.recovery_stabilisation_started_at = now_utc
        else:
            updated.recovery_stabilisation_started_at = None
    return updated


def check_optimisation_gates(
    *,
    state: HysteresisState,
    config: GovernorConfig,
    now: datetime,
) -> tuple[bool, list[str]]:
    """Return (allowed, blocking_reasons) for a visibility-reducing optimisation transition."""
    now_utc = _utc(now)
    reasons: list[str] = []

    if state.consecutive_healthy_count < config.min_consecutive_healthy_evaluations:
        reasons.append(
            f"Consecutive healthy evaluations {state.consecutive_healthy_count} < "
            f"required {config.min_consecutive_healthy_evaluations}."
        )
    if state.healthy_since is not None:
        h_dur = (now_utc - _utc(state.healthy_since)).total_seconds()
        if h_dur < config.min_healthy_observation_seconds:
            reasons.append(
                f"Healthy observation duration {h_dur:.0f}s < "
                f"required {config.min_healthy_observation_seconds}s."
            )
    if state.recovery_stabilisation_started_at is not None:
        r_dur = (now_utc - _utc(state.recovery_stabilisation_started_at)).total_seconds()
        if r_dur < config.recovery_stabilisation_seconds:
            reasons.append(
                f"Recovery stabilisation {r_dur:.0f}s < "
                f"required {config.recovery_stabilisation_seconds}s."
            )
    if state.last_optimisation_transition_at is not None:
        cd = (now_utc - _utc(state.last_optimisation_transition_at)).total_seconds()
        if cd < config.optimisation_cooldown_seconds:
            reasons.append(
                f"Optimisation cooldown active ({cd:.0f}s < "
                f"{config.optimisation_cooldown_seconds}s)."
            )
    if state.last_failure_at is not None:
        fb = (now_utc - _utc(state.last_failure_at)).total_seconds()
        if fb < config.failure_backoff_seconds:
            reasons.append(
                f"Deployment failure backoff active ({fb:.0f}s < "
                f"{config.failure_backoff_seconds}s)."
            )

    recent = [
        ts
        for ts in state.recent_auto_transition_timestamps
        if (now_utc - _utc(ts)).total_seconds() < 3600
    ]
    if len(recent) >= config.max_auto_transitions_per_hour:
        reasons.append(
            f"Hourly automatic transition limit reached "
            f"({len(recent)}/{config.max_auto_transitions_per_hour})."
        )

    return len(reasons) == 0, reasons
