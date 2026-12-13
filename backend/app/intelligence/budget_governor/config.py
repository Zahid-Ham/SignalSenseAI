"""Validated configuration for the Incident-Aware Telemetry Budget Governor (Command 14)."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

ControlMode = Literal["disabled", "advisory", "automatic", "manual_override"]
DisableBehavior = Literal["preserve_current", "restore_baseline"]


class GovernorConfig(BaseModel):
    """Configurable hysteresis, cooldown, and control settings for the Budget Governor."""

    algorithm_version: str = Field(default="1.0.0", min_length=1, max_length=32)
    control_mode: ControlMode = "disabled"
    disable_behavior: DisableBehavior = "preserve_current"
    evaluation_interval_seconds: int = Field(default=30, ge=5, le=3600)
    min_healthy_observation_seconds: int = Field(default=60, ge=0, le=3600)
    min_consecutive_healthy_evaluations: int = Field(default=2, ge=1, le=20)
    min_independent_observation_windows: int = Field(default=2, ge=1, le=20)
    recovery_stabilisation_seconds: int = Field(default=30, ge=0, le=3600)
    optimisation_cooldown_seconds: int = Field(default=60, ge=0, le=7200)
    failure_backoff_seconds: int = Field(default=120, ge=10, le=7200)
    max_auto_transitions_per_hour: int = Field(default=12, ge=1, le=120)
    max_health_age_seconds: int = Field(default=600, ge=30, le=3600)
    max_cost_age_seconds: int = Field(default=3600, ge=60, le=86400)


class BudgetConfig(BaseModel):
    """Configurable monthly telemetry budget and warning thresholds (Decimal-safe)."""

    monthly_budget_usd: Decimal = Field(default=Decimal("200.00"), gt=Decimal("0"))
    metrics_budget_usd: Decimal | None = Field(default=None, gt=Decimal("0"))
    logs_budget_usd: Decimal | None = Field(default=None, gt=Decimal("0"))
    traces_budget_usd: Decimal | None = Field(default=None, gt=Decimal("0"))
    service_allocations_usd: dict[str, Decimal] = Field(default_factory=dict)
    currency: str = Field(default="USD", min_length=3, max_length=8)
    warning_threshold_pct: float = Field(default=80.0, gt=0.0, le=100.0)
