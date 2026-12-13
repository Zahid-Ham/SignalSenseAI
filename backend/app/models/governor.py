"""SQLAlchemy ORM models for the Incident-Aware Telemetry Budget Governor (Command 14)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class GovernorStateRecord(Base):
    """Singleton persisted state of the Budget Governor."""

    __tablename__ = "governor_state"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="singleton")
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    operating_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="baseline")
    verified_active_profile: Mapped[str] = mapped_column(
        String(32), nullable=False, default="baseline"
    )
    desired_profile: Mapped[str] = mapped_column(String(32), nullable=False, default="baseline")
    hysteresis_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    last_evaluated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_transition_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_incident_detected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )


class GovernorBudgetRecord(Base):
    """Persisted monthly telemetry budget configuration."""

    __tablename__ = "governor_budgets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="default")
    budget_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )


class GovernorProfileAuthorisationRecord(Base):
    """Standing authorisation binding an operator-approved immutable profile and config hash."""

    __tablename__ = "governor_profile_authorisations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    profile_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    policy_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    policy_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    config_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    allowed_directions_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    authorised_by: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    authorised_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GovernorDecisionRecord(Base):
    """Explainable decision record produced by each governor evaluation."""

    __tablename__ = "governor_decisions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    previous_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    desired_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    current_active_profile: Mapped[str] = mapped_column(String(32), nullable=False)
    requested_profile: Mapped[str] = mapped_column(String(32), nullable=False)
    decision_reason: Mapped[str] = mapped_column(Text, nullable=False)
    deployment_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    deployment_authorised: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    decision_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class GovernorTransitionRecord(Base):
    """Profile transition request and execution lifecycle record."""

    __tablename__ = "governor_transitions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    decision_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    from_profile: Mapped[str] = mapped_column(String(32), nullable=False)
    to_profile: Mapped[str] = mapped_column(String(32), nullable=False)
    from_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    to_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    policy_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    policy_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deployment_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_config_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    trigger_reason: Mapped[str] = mapped_column(Text, nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GovernorManualOverrideRecord(Base):
    """Time-bounded operator manual override record."""

    __tablename__ = "governor_manual_overrides"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    target_profile: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GovernorBudgetExceptionRecord(Base):
    """Recorded budget exception when incident visibility exceeds monthly budget."""

    __tablename__ = "governor_budget_exceptions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    decision_id: Mapped[str] = mapped_column(String(64), nullable=False)
    health_state: Mapped[str] = mapped_column(String(32), nullable=False)
    monthly_budget_usd: Mapped[str] = mapped_column(String(32), nullable=False)
    projected_monthly_cost_usd: Mapped[str] = mapped_column(String(32), nullable=False)
    overrun_usd: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
