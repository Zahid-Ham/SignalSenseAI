"""Typed domain models for SignalSense AI Telemetry Policy Management (Command 13)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

PolicyCategory = Literal[
    "baseline_preservation",
    "repetitive_log_filter",
    "healthy_trace_tail_sampling",
    "error_trace_preservation",
    "slow_trace_preservation",
    "combined_log_and_trace",
]

PolicyLifecycleStatus = Literal[
    "draft",
    "validated",
    "validation_failed",
    "approved",
    "applying",
    "applied",
    "deployment_failed",
    "rollback_pending",
    "rolled_back",
    "rollback_failed",
    "superseded",
    "rejected",
    "archived",
]

DriftStatus = Literal[
    "in_sync",
    "drift_detected",
    "runtime_unknown",
    "verification_pending",
]

SupportedSignal = Literal["metrics", "logs", "traces", "multi"]

# Strictly allowlisted action types deployable through the Collector
DEPLOYABLE_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "apply_collector_log_filter",
        "apply_collector_tail_sampling_policy",
        "baseline_preservation",
    }
)

# Non-deployable source-level or protected actions
NON_DEPLOYABLE_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "remove_or_bound_high_cardinality_label",
        "apply_collector_metric_attribute_filter",
        "manual_instrumentation_review",
        "no_action_protected",
    }
)


def _validate_safe_identifier(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty.")
    forbidden = (";", "|", "&", "`", "$", "(", ")", "<", ">", "\n", "\r", "..", "/", "\\")
    # Allow single '/' only in canonical service IDs like 'signalsense-demo/payment-service'
    if field_name == "target_service":
        forbidden = (";", "|", "&", "`", "$", "(", ")", "<", ">", "\n", "\r", "..", "\\")
    if any(tok in cleaned for tok in forbidden):
        raise ValueError(f"{field_name} contains forbidden characters: {cleaned!r}")
    return cleaned


class LogFilterParams(BaseModel):
    """Allowlisted parameters for narrowly scoped synthetic repetitive-noise log filtering."""

    target_service_name: str = Field(min_length=1, max_length=128)
    noise_type: Literal["repetitive_log"] = "repetitive_log"
    outcome: Literal["routine_ok"] = "routine_ok"
    body_prefix: Literal["demo_noise_repetitive_log"] = "demo_noise_repetitive_log"
    max_severity_number: int = Field(default=9, ge=1, le=9)  # INFO or lower only; never WARN/ERROR
    effective_matching_drop_fraction: float = Field(default=1.0, ge=1.0, le=1.0)

    @field_validator("target_service_name")
    @classmethod
    def _clean_service(cls, value: str) -> str:
        return _validate_safe_identifier(value, "target_service_name")


class TraceSamplingParams(BaseModel):
    """Allowlisted parameters for whole-trace Collector tail_sampling."""

    target_service_name: str = Field(min_length=1, max_length=128)
    healthy_sampling_percentage: float = Field(default=25.0, ge=5.0, le=100.0)
    decision_wait_seconds: int = Field(default=10, ge=5, le=30)
    num_traces: int = Field(default=5000, ge=500, le=50000)
    expected_new_traces_per_sec: int = Field(default=100, ge=10, le=5000)
    slow_trace_threshold_ms: int = Field(default=500, ge=100, le=10000)
    preserve_error_status: bool = True
    preserve_fault_modes: list[str] = Field(
        default_factory=lambda: ["technical_error", "timeout_simulation", "slow"]
    )
    preserve_outcomes: list[str] = Field(
        default_factory=lambda: ["technical_error", "payment_declined", "business_decline"]
    )

    @field_validator("target_service_name")
    @classmethod
    def _clean_service(cls, value: str) -> str:
        return _validate_safe_identifier(value, "target_service_name")


class PolicyConfigParams(BaseModel):
    """Typed policy parameters used to deterministically generate Collector YAML."""

    category: PolicyCategory
    log_filter: LogFilterParams | None = None
    trace_sampling: TraceSamplingParams | None = None
    preserve_baseline_metrics: bool = True
    notes: str | None = Field(default=None, max_length=500)


class PolicySpec(BaseModel):
    """Full typed domain representation of an immutable policy version."""

    policy_id: str
    version: int = Field(ge=1)
    name: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=5, max_length=1000)
    category: PolicyCategory
    signal: SupportedSignal
    target_service: str
    target_operation: str | None = None
    recommendation_id: str | None = None
    recommendation_version: int | None = None
    evidence_references: dict[str, Any] = Field(default_factory=dict)
    proposed_action: dict[str, Any] = Field(default_factory=dict)
    parameters: PolicyConfigParams
    protection_constraints: list[str] = Field(default_factory=list)
    risk_assessment: Literal["low", "medium", "high", "unacceptable", "unknown"]
    estimated_impact: dict[str, Any] = Field(default_factory=dict)
    financial_assumptions: dict[str, Any] = Field(default_factory=dict)
    required_health_conditions: dict[str, Any] = Field(default_factory=dict)
    validation_requirements: list[str] = Field(default_factory=list)
    approval_requirements: list[str] = Field(default_factory=list)
    config_hash: str | None = None
    baseline_config_hash: str | None = None
    status: PolicyLifecycleStatus = "draft"
    created_at: datetime
    updated_at: datetime
    approved_at: datetime | None = None
    deployed_at: datetime | None = None
    rollback_requirements: list[str] = Field(default_factory=list)
    algorithm_version: str = "1.0.0"
    schema_version: str = "1.0.0"


class ValidationCheckItem(BaseModel):
    """Single validation check outcome."""

    name: str
    passed: bool
    severity: Literal["info", "warning", "error"] = "info"
    message: str


class ValidationResult(BaseModel):
    """Layered policy validation report."""

    policy_id: str
    version: int
    status: Literal["passed", "failed"]
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    passed_checks: list[str] = Field(default_factory=list)
    failed_checks: list[str] = Field(default_factory=list)
    checks: list[ValidationCheckItem] = Field(default_factory=list)
    candidate_config_hash: str | None = None
    baseline_config_hash: str | None = None
    official_collector_validated: bool = False
    official_collector_output: str | None = None
    health_evaluation_id: str | None = None
    validated_at: datetime
    expires_at: datetime


class ConfigDiffResult(BaseModel):
    """Structured and unified diff between baseline/active config and candidate config."""

    policy_id: str
    version: int
    baseline_config_hash: str
    candidate_config_hash: str
    unified_diff: str
    added_processors: list[str] = Field(default_factory=list)
    removed_processors: list[str] = Field(default_factory=list)
    modified_pipelines: list[str] = Field(default_factory=list)
    changed_parameters: dict[str, Any] = Field(default_factory=dict)
    affected_signals: list[str] = Field(default_factory=list)
    affected_services: list[str] = Field(default_factory=list)
    expected_consequences: list[str] = Field(default_factory=list)
    diagnostic_safeguards: list[str] = Field(default_factory=list)


class DryRunResult(BaseModel):
    """Non-mutating dry-run verification output."""

    policy_id: str
    version: int
    validation: ValidationResult
    diff: ConfigDiffResult
    estimated_impact: dict[str, Any] = Field(default_factory=dict)
    deployment_prerequisites: list[str] = Field(default_factory=list)
    active_config_hash_before: str
    active_config_hash_after: str
    dry_run_non_mutating_verified: bool = True


class ApprovalBinding(BaseModel):
    """Immutable approval binding tied to exact policy version and candidate hash."""

    approval_id: str
    policy_id: str
    policy_version: int
    candidate_config_hash: str
    baseline_config_hash: str
    validation_id: str
    approved_by: str
    approval_reason: str
    approved_at: datetime
    expires_at: datetime


class DeploymentPreflightResult(BaseModel):
    """Pre-deployment independent safety check result."""

    passed: bool
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    active_config_hash: str | None = None
    expected_baseline_hash: str | None = None
    drift_status: DriftStatus = "runtime_unknown"
    health_state: str | None = None
    checked_at: datetime


class GovernorPolicyContract(BaseModel):
    """Typed read-only contract prepared for future Command 14 Budget Governor."""

    verified_active_policy_id: str | None = None
    verified_active_policy_version: int | None = None
    current_policy_mode: Literal["baseline", "healthy_optimised", "custom_policy", "unknown"] = (
        "baseline"
    )
    approved_policy_versions: list[dict[str, Any]] = Field(default_factory=list)
    baseline_config_hash: str | None = None
    active_config_hash: str | None = None
    known_good_rollback_hash: str | None = None
    deployment_readiness: bool = False
    deployment_lock_active: bool = False
    drift_status: DriftStatus = "runtime_unknown"
    last_deployment_outcome: str | None = None
    policy_protection_constraints: list[str] = Field(default_factory=list)
    health_evidence: dict[str, Any] = Field(default_factory=dict)
    policy_expires_at: datetime | None = None
    profiles: dict[str, dict[str, Any]] = Field(default_factory=dict)
    operational_limitations: list[str] = Field(default_factory=list)
    generated_at: datetime
