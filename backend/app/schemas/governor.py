"""Pydantic API schemas for the Incident-Aware Telemetry Budget Governor (Command 14)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.intelligence.adaptive_sampling.sampling_profiles import ProfileKind
from app.intelligence.budget_governor.config import (
    BudgetConfig,
    ControlMode,
    DisableBehavior,
    GovernorConfig,
)


class UpdateGovernorSettingsRequest(BaseModel):
    control_mode: ControlMode | None = None
    disable_behavior: DisableBehavior | None = None
    evaluation_interval_seconds: int | None = Field(default=None, ge=5, le=3600)
    min_healthy_observation_seconds: int | None = Field(default=None, ge=0, le=3600)
    min_consecutive_healthy_evaluations: int | None = Field(default=None, ge=1, le=20)
    recovery_stabilisation_seconds: int | None = Field(default=None, ge=0, le=3600)
    optimisation_cooldown_seconds: int | None = Field(default=None, ge=0, le=7200)
    failure_backoff_seconds: int | None = Field(default=None, ge=10, le=7200)
    max_auto_transitions_per_hour: int | None = Field(default=None, ge=1, le=120)


class EnableGovernorRequest(BaseModel):
    mode: ControlMode = "advisory"
    actor: str = Field(default="local-operator", min_length=2, max_length=128)
    reason: str = Field(default="Operator enabled Budget Governor", min_length=5, max_length=500)


class DisableGovernorRequest(BaseModel):
    disable_behavior: DisableBehavior | None = None
    actor: str = Field(default="local-operator", min_length=2, max_length=128)
    reason: str = Field(default="Operator disabled Budget Governor", min_length=5, max_length=500)


class AuthoriseProfileRequest(BaseModel):
    profile_id: ProfileKind
    policy_id: str | None = None
    policy_version: int | None = None
    authorised_by: str = Field(default="local-operator", min_length=2, max_length=128)
    reason: str = Field(min_length=5, max_length=500)
    ttl_hours: int = Field(default=24, ge=1, le=168)


class ManualOverrideRequest(BaseModel):
    target_profile: ProfileKind
    actor: str = Field(default="local-operator", min_length=2, max_length=128)
    reason: str = Field(min_length=5, max_length=500)
    duration_minutes: int = Field(default=30, ge=1, le=1440)


class EvaluateGovernorRequest(BaseModel):
    execute_if_authorised: bool = True


__all__ = [
    "AuthoriseProfileRequest",
    "BudgetConfig",
    "DisableGovernorRequest",
    "EnableGovernorRequest",
    "EvaluateGovernorRequest",
    "GovernorConfig",
    "ManualOverrideRequest",
    "UpdateGovernorSettingsRequest",
]
