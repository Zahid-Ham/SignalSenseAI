"""Validated Pydantic schemas for scenarios, workload plans, ground truth, and summaries."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from simulator.config import DEFAULT_LIMITS, validate_local_target_url

FaultMode = Literal["none", "technical_error", "payment_decline", "slow", "timeout_simulation"]
NoiseMode = Literal["none", "high_cardinality", "repetitive_logs", "all"]
OutcomeCategory = Literal[
    "success",
    "business_decline",
    "validation_or_business_reject",
    "not_found",
    "technical_error",
    "downstream_error",
    "timeout",
    "network_error",
    "skipped",
]


class SyntheticOrderItem(BaseModel):
    """Order line item using integer minor currency units."""

    sku: str = Field(min_length=1, max_length=32)
    quantity: int = Field(default=1, ge=1, le=20)
    unit_price_cents: int = Field(gt=0, le=10_000_000)


class RequestMix(BaseModel):
    """Relative weights for endpoint selection within a scenario or phase."""

    checkout_weight: float = Field(default=0.8, ge=0.0)
    user_lookup_weight: float = Field(default=0.2, ge=0.0)
    order_create_weight: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _ensure_positive_sum(self) -> "RequestMix":
        if self.checkout_weight + self.user_lookup_weight + self.order_create_weight <= 0.0:
            raise ValueError("At least one request_mix weight must be greater than 0.")
        return self


class WorkloadPhase(BaseModel):
    """Named workload phase with bounded rate, fault, latency, and noise settings."""

    name: str = Field(min_length=1, max_length=64)
    duration_seconds: float = Field(gt=0.0, le=DEFAULT_LIMITS.max_duration_seconds)
    target_rps: float = Field(gt=0.0, le=DEFAULT_LIMITS.hard_max_rps)
    request_mix: RequestMix | None = None
    technical_error_prob: float = Field(default=0.0, ge=0.0, le=1.0)
    payment_decline_prob: float = Field(default=0.0, ge=0.0, le=1.0)
    slow_prob: float = Field(default=0.0, ge=0.0, le=1.0)
    latency_ms: int = Field(default=0, ge=0, le=DEFAULT_LIMITS.max_latency_ms)
    high_cardinality_noise: bool = False
    repetitive_log_noise: bool = False

    @model_validator(mode="after")
    def _validate_probabilities(self) -> "WorkloadPhase":
        total_fault_prob = self.technical_error_prob + self.payment_decline_prob + self.slow_prob
        if total_fault_prob > 1.0 + 1e-9:
            raise ValueError(
                f"Phase {self.name!r} fault probabilities sum to {total_fault_prob:.3f} (> 1.0)."
            )
        if self.slow_prob > 0.0 and self.latency_ms == 0:
            raise ValueError(f"Phase {self.name!r} sets slow_prob > 0 but latency_ms == 0.")
        return self


class ScenarioConfig(BaseModel):
    """Top-level validated scenario specification."""

    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=500)
    version: str = Field(default="1.0.0", min_length=1, max_length=32)
    seed: int = Field(default=42, ge=0)
    target_url: str = "http://127.0.0.1:8001"
    request_timeout_seconds: float = Field(default=10.0, gt=0.1, le=60.0)
    max_concurrency: int = Field(default=5, ge=1, le=DEFAULT_LIMITS.hard_max_concurrency)
    max_total_requests: int = Field(default=500, ge=1, le=DEFAULT_LIMITS.max_total_requests)
    user_ids: list[str] = Field(
        default_factory=lambda: ["user-101", "user-102", "user-104"], min_length=1
    )
    order_items: list[SyntheticOrderItem] = Field(
        default_factory=lambda: [
            SyntheticOrderItem(sku="sku-widget-01", quantity=1, unit_price_cents=1999),
            SyntheticOrderItem(sku="sku-gadget-02", quantity=2, unit_price_cents=2450),
            SyntheticOrderItem(sku="sku-sensor-03", quantity=1, unit_price_cents=4900),
        ],
        min_length=1,
    )
    request_mix: RequestMix = Field(default_factory=RequestMix)
    phases: list[WorkloadPhase] = Field(min_length=1)

    @field_validator("target_url")
    @classmethod
    def _validate_target(cls, value: str) -> str:
        return validate_local_target_url(value)

    @model_validator(mode="after")
    def _validate_totals(self) -> "ScenarioConfig":
        total_duration = sum(p.duration_seconds for p in self.phases)
        if total_duration > DEFAULT_LIMITS.max_duration_seconds:
            raise ValueError(
                f"Total scenario duration {total_duration:.1f}s exceeds limit "
                f"({DEFAULT_LIMITS.max_duration_seconds}s)."
            )
        return self


class PlannedRequest(BaseModel):
    """Single deterministic request planned prior to execution."""

    sequence_number: int = Field(ge=0)
    phase_name: str
    planned_offset_s: float = Field(ge=0.0)
    method: Literal["GET", "POST"]
    endpoint: str
    payload: dict[str, Any] | None = None
    correlation_id: str
    intended_fault_mode: FaultMode = "none"
    intended_latency_ms: int = Field(default=0, ge=0)
    intended_noise_mode: NoiseMode = "none"


class RequestRecord(BaseModel):
    """Independent ground-truth record for one planned request."""

    run_id: str
    scenario_name: str
    scenario_version: str
    seed: int
    workload_plan_fingerprint: str
    sequence_number: int
    phase_name: str
    correlation_id: str
    planned_offset_s: float
    actual_start_utc: datetime | None = None
    actual_end_utc: datetime | None = None
    method: str
    endpoint: str
    intended_fault_mode: FaultMode
    intended_latency_ms: int
    intended_noise_mode: NoiseMode
    executed: bool
    status_code: int | None = None
    application_outcome: str | None = None
    outcome_category: OutcomeCategory
    duration_ms: float | None = None
    scheduling_delay_ms: float | None = None
    is_technical_failure: bool = False
    is_business_decline: bool = False
    is_timeout: bool = False
    trace_id: str | None = None
    error_category: str | None = None


class PhaseSummary(BaseModel):
    """Aggregated statistics for a single workload phase."""

    phase_name: str
    planned_requests: int
    executed_requests: int
    skipped_requests: int
    success_count: int
    business_decline_count: int
    technical_failure_count: int
    timeout_count: int
    mean_duration_ms: float | None = None
    p95_duration_ms: float | None = None


class ExperimentSummary(BaseModel):
    """Experiment-level ground-truth summary."""

    run_id: str
    scenario_name: str
    scenario_version: str
    seed: int
    workload_plan_fingerprint: str
    config_fingerprint: str
    started_at_utc: datetime
    ended_at_utc: datetime
    planned_duration_s: float
    actual_duration_s: float
    planned_request_count: int
    executed_request_count: int
    completed_request_count: int
    skipped_request_count: int
    successful_request_count: int
    business_decline_count: int
    client_error_count: int
    technical_failure_count: int
    timeout_count: int
    network_error_count: int
    planned_fault_count: int
    observed_technical_failure_count: int
    achieved_rps: float
    max_observed_concurrency: int
    mean_duration_ms: float | None = None
    median_duration_ms: float | None = None
    p95_duration_ms: float | None = None
    p99_duration_ms: float | None = None
    max_duration_ms: float | None = None
    percentile_method: str = "linear_interpolation"
    trace_id_coverage_count: int
    phase_stats: list[PhaseSummary]
    endpoint_stats: dict[str, int]
    output_dir: str
    completion_status: Literal["completed", "interrupted", "failed"]


class ExperimentManifest(BaseModel):
    """Reproducibility manifest recorded for every simulator run."""

    run_id: str
    simulator_version: str = "0.1.0"
    scenario_snapshot: dict[str, Any]
    config_fingerprint: str
    workload_plan_fingerprint: str
    seed: int
    dependency_versions: dict[str, str]
    demo_service_version: str = "0.1.0"
    observability_versions: dict[str, str]
    collector_baseline_fingerprint: str | None = None
    git_commit: str | None = None
    git_dirty: bool | None = None
    started_at_utc: datetime
    ended_at_utc: datetime | None = None
    run_status: Literal["running", "completed", "interrupted", "failed"]
    deviations: list[str] = Field(default_factory=list)
