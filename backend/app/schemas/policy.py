"""Pydantic API schemas for Policy Management, Deployments, Rollbacks, and Audit (Command 13)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.policies.models import (
    ConfigDiffResult,
    DriftStatus,
    DryRunResult,
    GovernorPolicyContract,
    PolicyConfigParams,
    ValidationResult,
)


class CreatePolicyRequest(BaseModel):
    """Create a policy draft either from a recommendation_id or explicit allowlisted params."""

    recommendation_id: str | None = None
    name: str | None = Field(default=None, min_length=3, max_length=160)
    description: str | None = Field(default=None, min_length=5, max_length=1000)
    target_service: str | None = Field(default=None, max_length=128)
    parameters: PolicyConfigParams | None = None
    healthy_sampling_percentage: float | None = Field(default=None, ge=5.0, le=100.0)


class CreatePolicyVersionRequest(BaseModel):
    """Create a new immutable version of an existing policy."""

    parameters: PolicyConfigParams
    reason: str = Field(min_length=5, max_length=500)


class ValidatePolicyRequest(BaseModel):
    run_official_collector: bool = False


class ApprovePolicyRequest(BaseModel):
    approved_by: str = Field(default="local-operator", min_length=2, max_length=128)
    approval_reason: str = Field(min_length=5, max_length=500)
    approval_ttl_hours: int = Field(default=24, ge=1, le=168)


class ApplyPolicyRequest(BaseModel):
    requested_by: str = Field(default="local-operator", min_length=2, max_length=128)


class RollbackPolicyRequest(BaseModel):
    deployment_id: str | None = None
    reason: str = Field(min_length=5, max_length=500)
    actor: str = Field(default="local-operator", min_length=2, max_length=128)


class ReconcileDeploymentRequest(BaseModel):
    status: str
    runtime_verified: bool = False
    verification_details: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    restored_config_hash: str | None = None
    actor: str = "local-operator"


class PolicyVersionResponse(BaseModel):
    policy_id: str
    version: int
    status: str
    parameters: dict[str, Any]
    protection_constraints: list[str]
    risk_assessment: str
    estimated_impact: dict[str, Any]
    financial_assumptions: dict[str, Any]
    required_health_conditions: dict[str, Any]
    validation_requirements: list[str]
    approval_requirements: list[str]
    rollback_requirements: list[str]
    config_hash: str | None = None
    baseline_config_hash: str | None = None
    algorithm_version: str
    schema_version: str
    created_at: datetime
    updated_at: datetime
    approved_at: datetime | None = None
    deployed_at: datetime | None = None


class PolicySummaryItem(BaseModel):
    id: str
    name: str
    description: str
    category: str
    signal: str
    target_service: str
    recommendation_id: str | None = None
    current_version: int
    latest_status: str
    created_at: datetime
    updated_at: datetime


class PolicyDetailResponse(PolicySummaryItem):
    target_operation: str | None = None
    recommendation_version: int | None = None
    active_version_detail: PolicyVersionResponse
    latest_validation: ValidationResult | None = None
    latest_approval: dict[str, Any] | None = None


class PolicyListResponse(BaseModel):
    items: list[PolicySummaryItem]
    total: int
    limit: int
    offset: int


class PolicyDeploymentResponse(BaseModel):
    id: str
    policy_id: str
    policy_version: int
    approval_id: str
    status: str
    deployment_mode: str
    candidate_config_hash: str
    baseline_config_hash: str
    previous_active_hash: str | None = None
    backup_file_path: str | None = None
    staged_file_path: str | None = None
    preflight: dict[str, Any]
    verification: dict[str, Any]
    runtime_verified: bool
    error_message: str | None = None
    requested_by: str
    requested_at: datetime
    completed_at: datetime | None = None
    operator_command: str | None = None


class ConfigurationStatusResponse(BaseModel):
    baseline_config_hash: str | None = None
    active_config_hash: str | None = None
    drift_status: DriftStatus
    drift_message: str
    deployment_lock_active: bool
    verified_active_policy_id: str | None = None
    verified_active_policy_version: int | None = None
    last_deployment_at: datetime | None = None
    last_deployment_outcome: str | None = None
    current_policy_mode: str
    governor_contract: GovernorPolicyContract


class PolicySummaryResponse(BaseModel):
    total_policies: int
    draft_policies: int
    validated_policies: int
    approved_policies: int
    applied_policies: int
    pending_deployments: int
    failed_deployments: int
    rollback_count: int
    active_config_hash: str | None = None
    configuration_verification_status: str
    configuration_drift_status: DriftStatus
    last_deployment_at: datetime | None = None
    current_policy_mode: str
    warnings: list[str] = Field(default_factory=list)


__all__ = [
    "ApplyPolicyRequest",
    "ApprovePolicyRequest",
    "ConfigDiffResult",
    "ConfigurationStatusResponse",
    "CreatePolicyRequest",
    "CreatePolicyVersionRequest",
    "DryRunResult",
    "PolicyDeploymentResponse",
    "PolicyDetailResponse",
    "PolicyListResponse",
    "PolicySummaryItem",
    "PolicySummaryResponse",
    "PolicyVersionResponse",
    "ReconcileDeploymentRequest",
    "RollbackPolicyRequest",
    "ValidatePolicyRequest",
]
