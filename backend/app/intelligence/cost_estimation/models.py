"""Typed domain models for telemetry volume provenance, cost attribution, and savings."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

ProvenanceCategory = Literal[
    "directly_measured",
    "derived_from_counters",
    "sample_based_estimate",
    "configured_assumption",
    "hypothetical_projection",
    "unavailable",
]

CompletenessStatus = Literal["complete", "partial", "insufficient", "unavailable"]


class MeasurementProvenance(BaseModel):
    """Provenance record for a single telemetry quantity feeding financial estimation."""

    signal: Literal["metrics", "logs", "traces", "shared"]
    service_scope: str
    measurement_name: str
    value: Decimal | None = None
    unit: str
    window_start: datetime
    window_end: datetime
    source_backend: str
    method: str
    provenance_category: ProvenanceCategory
    sample_size: int | None = None
    completeness: CompletenessStatus = "complete"
    confidence: Literal["low", "medium", "high"] = "medium"
    assumptions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class VolumeEstimateBundle(BaseModel):
    """Collected telemetry quantities and provenance across metrics, logs, and traces."""

    window_start: datetime
    window_end: datetime
    observation_seconds: Decimal
    provenance: list[MeasurementProvenance] = Field(default_factory=list)
    metrics_available: bool = False
    logs_available: bool = False
    traces_available: bool = False

    # Metrics quantities
    active_series_total: int | None = None
    active_series_by_service: dict[str, int] = Field(default_factory=dict)
    metric_samples_observed: Decimal | None = None
    metric_samples_by_service: dict[str, Decimal] = Field(default_factory=dict)

    # Logs quantities
    log_records_observed: Decimal | None = None
    log_records_by_service: dict[str, Decimal] = Field(default_factory=dict)
    log_estimated_bytes_observed: Decimal | None = None
    log_estimated_bytes_by_service: dict[str, Decimal] = Field(default_factory=dict)

    # Traces quantities
    accepted_spans_observed: Decimal | None = None
    exported_spans_observed: Decimal | None = None
    spans_by_service: dict[str, Decimal] = Field(default_factory=dict)
    trace_estimated_bytes_observed: Decimal | None = None
    trace_estimated_bytes_by_service: dict[str, Decimal] = Field(default_factory=dict)

    warnings: list[str] = Field(default_factory=list)


class CostComponentEstimate(BaseModel):
    """Transparent financial calculation for one billing component."""

    component_name: str
    signal: Literal["metrics", "logs", "traces"]
    service_id: str = "all"
    quantity_observed: Decimal | None = None
    quantity_monthly: Decimal | None = None
    quantity_unit: str
    applied_rate: Decimal
    pricing_unit: str
    formula: str
    observed_window_cost: Decimal | None = None
    daily_cost: Decimal | None = None
    monthly_cost: Decimal | None = None
    currency: str
    provenance_category: ProvenanceCategory
    assumptions: list[str] = Field(default_factory=list)
    confidence: Literal["low", "medium", "high"] = "medium"
    available: bool = True


class ServiceCostAttribution(BaseModel):
    """Per-service monthly cost attribution with explicit allocation basis."""

    service_id: str
    service_name: str
    service_namespace: str
    metrics_monthly_cost: Decimal | None = None
    logs_monthly_cost: Decimal | None = None
    traces_monthly_cost: Decimal | None = None
    total_attributable_monthly_cost: Decimal
    currency: str
    allocation_basis: dict[str, str] = Field(default_factory=dict)
    is_estimated: bool = True
    limitations: list[str] = Field(default_factory=list)


class SavingsScenarioValues(BaseModel):
    """Conservative, base, and optimistic monthly savings projections."""

    conservative_monthly_savings: Decimal
    base_monthly_savings: Decimal
    optimistic_monthly_savings: Decimal
    conservative_projected_cost: Decimal
    base_projected_cost: Decimal
    optimistic_projected_cost: Decimal
    assumptions: dict[str, str] = Field(default_factory=dict)


class SignalSavingsItem(BaseModel):
    """Signal-level or service-level savings estimate linked to waste findings."""

    signal: Literal["metrics", "logs", "traces"]
    service_id: str
    related_finding_ids: list[str] = Field(default_factory=list)
    baseline_monthly_cost: Decimal
    scenarios: SavingsScenarioValues
    currency: str
    diagnostic_risk: Literal["low", "medium", "high"]
    confidence: Literal["low", "medium", "high"]
    protection_status: Literal["eligible_for_review", "protected"] = "eligible_for_review"
    overlap_notes: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class CostSnapshotDomain(BaseModel):
    """Complete unit-safe cost snapshot prior to database persistence."""

    window_start: datetime
    window_end: datetime
    observation_seconds: Decimal
    pricing_profile_id: str
    pricing_profile_name: str
    pricing_version: str
    currency: str
    is_illustrative: bool
    completeness: CompletenessStatus
    components: list[CostComponentEstimate] = Field(default_factory=list)
    signal_breakdown: dict[str, dict[str, Any]] = Field(default_factory=dict)
    service_attributions: list[ServiceCostAttribution] = Field(default_factory=list)
    unattributed_monthly_cost: Decimal = Decimal("0")
    observed_window_total_cost: Decimal | None = None
    daily_total_cost: Decimal | None = None
    monthly_total_cost: Decimal | None = None
    provenance: list[MeasurementProvenance] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    algorithm_version: str = "1.0.0"
