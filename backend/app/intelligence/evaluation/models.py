"""Typed domain models for the Before-and-After Evaluation Engine (Command 15)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ExperimentType = Literal[
    "baseline_vs_optimised",
    "governor_effectiveness",
    "diagnostic_retention",
    "operational_overhead",
    "multi_scenario_report",
]

EvaluationStatus = Literal[
    "draft",
    "pending",
    "running",
    "collecting_results",
    "completed",
    "completed_with_limitations",
    "failed",
    "cancelled",
    "inconclusive",
]


class WorkloadCaptureMetadata(BaseModel):
    """Deterministic simulator run metadata and achieved workload statistics."""

    run_id: str
    scenario_name: str
    scenario_version: str = "1.0.0"
    seed: int
    workload_plan_fingerprint: str
    started_at: datetime
    ended_at: datetime
    planned_duration_s: float
    actual_duration_s: float
    planned_request_count: int
    completed_request_count: int
    successful_request_count: int
    technical_failure_count: int
    business_decline_count: int
    achieved_rps: float
    mean_duration_ms: float
    p95_duration_ms: float


class TelemetryCaptureSnapshot(BaseModel):
    """Measured telemetry quantities and provenance for one experiment run."""

    phase: Literal["baseline", "optimised"]
    config_hash: str
    policy_id: str | None = None
    deployment_id: str | None = None
    window_start: datetime
    window_end: datetime
    workload: WorkloadCaptureMetadata

    # Metrics
    active_metric_series: int | None = None
    http_requests_increase: float | None = None
    technical_errors_increase: float | None = None
    histogram_observations_increase: float | None = None
    high_cardinality_series: int | None = None

    # Logs
    total_log_records: int | None = None
    eligible_noise_logs: int | None = None
    protected_logs: int | None = None
    error_warn_logs: int | None = None
    estimated_log_bytes: int | None = None

    # Traces
    expected_traces: int | None = None
    observed_traces: int | None = None
    total_observed_spans: int | None = None

    # Collector & Infra
    collector_memory_mib: float | None = None
    collector_cpu_pct: float | None = None
    refused_spans: float | None = None
    failed_spans: float | None = None
    refused_logs: float | None = None
    failed_logs: float | None = None

    provenance: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class ComparabilityResult(BaseModel):
    """Explicit workload comparability assessment between baseline and optimised runs."""

    comparable: bool
    status: Literal["comparable", "comparable_with_normalisation", "inconclusive"]
    workload_plan_match: bool
    seed_match: bool
    scenario_match: bool
    baseline_requests: int
    optimised_requests: int
    request_delta_pct: float | None = None
    reasons: list[str] = Field(default_factory=list)


class SignalReductionMetric(BaseModel):
    """Unit-safe comparison of a single telemetry quantity."""

    name: str
    unit: str
    baseline_value: float | None = None
    optimised_value: float | None = None
    absolute_reduction: float | None = None
    reduction_pct: float | None = None
    normalised_baseline_per_req: float | None = None
    normalised_optimised_per_req: float | None = None
    normalised_reduction_pct: float | None = None
    status: Literal["measured", "unavailable", "inconclusive", "not_supported"]
    note: str | None = None


class RetentionCategoryResult(BaseModel):
    """Independent ground-truth diagnostic retention result for one category."""

    category: str
    expected_count: int
    observed_count: int
    missing_count: int
    retention_pct: float | None = None
    avg_spans_per_trace: float | None = None
    status: Literal["verified", "not_tested", "degraded", "unavailable"]
    note: str | None = None


class FinancialComparisonResult(BaseModel):
    """Consistent pricing comparison separating achieved vs projected savings."""

    pricing_snapshot_id: str | None = None
    currency: str = "USD"
    is_illustrative: bool = True
    baseline_estimated_log_monthly_usd: str | None = None
    optimised_estimated_log_monthly_usd: str | None = None
    achieved_log_monthly_savings_usd: str | None = None
    achieved_log_savings_pct: float | None = None
    trace_optimisation_status: str = "deferred_unsupported"
    metric_optimisation_status: str = "projected_engineering_only"
    limitations: list[str] = Field(default_factory=list)


class GovernorEffectivenessResult(BaseModel):
    """Measured governor transition and responsiveness metrics."""

    incident_injection_at: datetime | None = None
    incident_detected_at: datetime | None = None
    governor_decision_at: datetime | None = None
    transition_requested_at: datetime | None = None
    deployment_started_at: datetime | None = None
    verified_restoration_at: datetime | None = None
    recovery_observed_at: datetime | None = None
    reoptimised_at: datetime | None = None

    injection_to_detection_seconds: float | None = None
    detection_to_request_seconds: float | None = None
    deployment_duration_seconds: float | None = None
    detection_to_restoration_seconds: float | None = None
    total_incident_to_restoration_seconds: float | None = None
    recovery_to_reoptimisation_seconds: float | None = None
    transitions_count: int = 0
    duplicate_transitions_prevented: int = 0
    budget_exceptions_recorded: int = 0
    notes: list[str] = Field(default_factory=list)


class EvaluationComparisonResult(BaseModel):
    """Complete unit-safe comparison across signals, retention, finance, and overhead."""

    comparability: ComparabilityResult
    signal_comparisons: list[SignalReductionMetric] = Field(default_factory=list)
    retention_results: list[RetentionCategoryResult] = Field(default_factory=list)
    financial_comparison: FinancialComparisonResult
    overhead: dict[str, Any] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
