"""Pydantic request and response schemas for pricing, cost snapshots, and simulations."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.intelligence.cost_estimation.pricing_engine import PricingProfileSpec
from app.intelligence.cost_estimation.units import require_fraction


class PricingProfileResponse(BaseModel):
    """Persisted pricing profile with version and illustrative metadata."""

    id: str
    profile_name: str
    description: str
    currency: str
    pricing_model_type: str
    pricing_version: str
    source_description: str
    is_illustrative: bool
    is_active: bool
    snapshot_id: str
    snapshot_hash: str
    spec: PricingProfileSpec
    created_at: datetime
    updated_at: datetime


class PricingProfileUpdateRequest(BaseModel):
    """Validated request to update or create the active pricing profile."""

    spec: PricingProfileSpec
    activate: bool = True


class PricingProfileListResponse(BaseModel):
    """List of configured pricing profiles."""

    total: int
    profiles: list[PricingProfileResponse]


class CostEstimateCreateRequest(BaseModel):
    """Request to compute and persist a cost snapshot (and optional savings estimate)."""

    window: str = Field(default="15m")
    start: datetime | None = None
    end: datetime | None = None
    service_namespace: str | None = None
    pricing_profile_id: str | None = None
    analysis_run_id: str | None = None
    include_savings: bool = True


class CostSnapshotResponse(BaseModel):
    """Persisted telemetry cost snapshot with provenance and attribution."""

    id: str
    pricing_profile_id: str
    pricing_snapshot_id: str
    analysis_run_id: str | None = None
    service_namespace: str | None = None
    window_start: datetime
    window_end: datetime
    window_preset: str | None = None
    observation_seconds: str
    currency: str
    is_illustrative: bool
    completeness: str
    observed_window_total_cost: str | None = None
    daily_total_cost: str | None = None
    monthly_total_cost: str | None = None
    unattributed_monthly_cost: str
    components: list[dict[str, Any]] = Field(default_factory=list)
    signal_breakdown: dict[str, Any] = Field(default_factory=dict)
    service_attributions: list[dict[str, Any]] = Field(default_factory=list)
    provenance: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    algorithm_version: str
    created_at: datetime


class CostSnapshotListResponse(BaseModel):
    """Paginated list of persisted cost snapshots."""

    total: int
    limit: int
    offset: int
    estimates: list[CostSnapshotResponse]


class SavingsEstimateResponse(BaseModel):
    """Persisted protection-aware savings estimate."""

    id: str
    cost_snapshot_id: str
    analysis_run_id: str | None = None
    pricing_snapshot_id: str
    currency: str
    baseline_monthly_cost: str
    conservative_monthly_savings: str
    base_monthly_savings: str
    optimistic_monthly_savings: str
    protected_findings_excluded: int
    eligible_findings_used: int
    items: list[dict[str, Any]] = Field(default_factory=list)
    calculation_version: str
    created_at: datetime


class WhatIfSimulationRequest(BaseModel):
    """Validated hypothetical optimisation scenario (read-only simulation)."""

    cost_snapshot_id: str | None = None
    analysis_run_id: str | None = None
    pricing_profile_id: str | None = None
    healthy_trace_retention_fraction: Decimal = Field(default=Decimal("0.25"))
    eligible_log_reduction_fraction: Decimal = Field(default=Decimal("0.70"))
    candidate_metric_series_reduction_fraction: Decimal = Field(default=Decimal("0.75"))
    metric_retention_days: int | None = Field(default=None, ge=1, le=3650)
    log_retention_days: int | None = Field(default=None, ge=1, le=3650)
    trace_retention_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator(
        "healthy_trace_retention_fraction",
        "eligible_log_reduction_fraction",
        "candidate_metric_series_reduction_fraction",
        mode="before",
    )
    @classmethod
    def _val_fraction(cls, v: object) -> Decimal:
        return require_fraction(v, field_name="simulation_fraction")


class WhatIfSimulationResponse(BaseModel):
    """Result of a read-only hypothetical what-if simulation."""

    cost_snapshot_id: str
    analysis_run_id: str | None = None
    pricing_profile_id: str
    baseline_monthly_cost: str
    projected_monthly_cost: str
    potential_monthly_savings: str
    savings_percentage: float
    currency: str
    signal_savings: dict[str, str]
    protected_findings_excluded: int
    assumptions: dict[str, str]
    warnings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
