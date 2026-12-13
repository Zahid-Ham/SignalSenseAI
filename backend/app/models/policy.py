"""SQLAlchemy ORM models for policies, versions, validations, approvals, and deployments."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class PolicyRecord(Base):
    """Logical policy identity across immutable versions."""

    __tablename__ = "policies"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    signal: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    target_service: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    target_operation: Mapped[str | None] = mapped_column(String(256), nullable=True)
    recommendation_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    recommendation_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    latest_status: Mapped[str] = mapped_column(
        String(48), nullable=False, default="draft", index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )


class PolicyVersionRecord(Base):
    """Immutable versioned policy specification and generated candidate config."""

    __tablename__ = "policy_versions"
    __table_args__ = (UniqueConstraint("policy_id", "version", name="uq_policy_version"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    policy_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("policies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(48), nullable=False, default="draft", index=True)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    protection_constraints_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    risk_assessment: Mapped[str] = mapped_column(String(32), nullable=False)
    estimated_impact_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    financial_assumptions_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    required_health_conditions_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    validation_requirements_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    approval_requirements_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    rollback_requirements_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    evidence_references_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    proposed_action_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    candidate_yaml: Mapped[str | None] = mapped_column(Text, nullable=True)
    config_hash: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    baseline_config_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    algorithm_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deployed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PolicyValidationRecord(Base):
    """Persisted layered validation result for a policy version."""

    __tablename__ = "policy_validations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    policy_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("policies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    official_collector_validated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    candidate_config_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    baseline_config_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    health_evaluation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    validated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PolicyApprovalRecord(Base):
    """Explicit human approval binding tied to exact version and candidate hash."""

    __tablename__ = "policy_approvals"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    policy_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("policies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    validation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_config_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    baseline_config_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    approved_by: Mapped[str] = mapped_column(String(128), nullable=False)
    approval_reason: Mapped[str] = mapped_column(Text, nullable=False)
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ConfigSnapshotRecord(Base):
    """Immutable Collector configuration snapshot (baseline, staged, backup, or active)."""

    __tablename__ = "config_snapshots"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    snapshot_kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    config_hash: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    yaml_content: Mapped[str] = mapped_column(Text, nullable=False)
    policy_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    policy_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )


class PolicyDeploymentRecord(Base):
    """Deployment operation tracking pending-operator, applied, failed, or rolled-back states."""

    __tablename__ = "policy_deployments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    policy_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("policies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    approval_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    deployment_mode: Mapped[str] = mapped_column(
        String(48), nullable=False, default="restricted_operator"
    )
    candidate_config_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    baseline_config_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    previous_active_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    backup_snapshot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    backup_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    staged_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    preflight_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    verification_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    runtime_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[str] = mapped_column(String(128), nullable=False, default="local-operator")
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PolicyRollbackRecord(Base):
    """Explicit record of automatic or manual Collector configuration rollbacks."""

    __tablename__ = "policy_rollbacks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    policy_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("policies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    deployment_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    trigger_type: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    target_backup_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    restored_config_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verification_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    actor: Mapped[str] = mapped_column(String(128), nullable=False, default="local-operator")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PolicyHistoryEventRecord(Base):
    """Lifecycle event audit trail per policy."""

    __tablename__ = "policy_history_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    policy_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("policies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(48), nullable=True)
    new_status: Mapped[str] = mapped_column(String(48), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), nullable=False, default="local-operator")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
