"""Repository for policies, immutable versions, validations, approvals, and deployments."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.policy import (
    ConfigSnapshotRecord,
    PolicyApprovalRecord,
    PolicyDeploymentRecord,
    PolicyHistoryEventRecord,
    PolicyRecord,
    PolicyRollbackRecord,
    PolicyValidationRecord,
    PolicyVersionRecord,
)
from app.policies.models import ApprovalBinding, PolicySpec, ValidationResult


def _utc_now() -> datetime:
    return datetime.now(UTC)


class PolicyRepository:
    """Data-access layer for policy management and deployment state."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_policy_and_version(
        self, spec: PolicySpec, candidate_yaml: str | None = None
    ) -> None:
        policy = PolicyRecord(
            id=spec.policy_id,
            name=spec.name,
            description=spec.description,
            category=spec.category,
            signal=spec.signal,
            target_service=spec.target_service,
            target_operation=spec.target_operation,
            recommendation_id=spec.recommendation_id,
            recommendation_version=spec.recommendation_version,
            current_version=spec.version,
            latest_status=spec.status,
            created_at=spec.created_at,
            updated_at=spec.updated_at,
        )
        ver = self._build_version_record(spec, candidate_yaml=candidate_yaml)
        self._session.add(policy)
        self._session.add(ver)
        self._session.flush()

    def create_new_version(self, spec: PolicySpec, candidate_yaml: str | None = None) -> None:
        policy = self.get_policy(spec.policy_id)
        if policy is None:
            raise KeyError(f"Policy {spec.policy_id!r} not found.")
        policy.current_version = spec.version
        policy.latest_status = spec.status
        policy.updated_at = spec.updated_at
        ver = self._build_version_record(spec, candidate_yaml=candidate_yaml)
        self._session.add(ver)
        self._session.flush()

    def _build_version_record(
        self, spec: PolicySpec, candidate_yaml: str | None = None
    ) -> PolicyVersionRecord:
        return PolicyVersionRecord(
            id=str(uuid.uuid4()),
            policy_id=spec.policy_id,
            version=spec.version,
            status=spec.status,
            parameters_json=spec.parameters.model_dump(mode="json"),
            protection_constraints_json=spec.protection_constraints,
            risk_assessment=spec.risk_assessment,
            estimated_impact_json=spec.estimated_impact,
            financial_assumptions_json=spec.financial_assumptions,
            required_health_conditions_json=spec.required_health_conditions,
            validation_requirements_json=spec.validation_requirements,
            approval_requirements_json=spec.approval_requirements,
            rollback_requirements_json=spec.rollback_requirements,
            evidence_references_json=spec.evidence_references,
            proposed_action_json=spec.proposed_action,
            candidate_yaml=candidate_yaml,
            config_hash=spec.config_hash,
            baseline_config_hash=spec.baseline_config_hash,
            algorithm_version=spec.algorithm_version,
            schema_version=spec.schema_version,
            created_at=spec.created_at,
            updated_at=spec.updated_at,
            approved_at=spec.approved_at,
            deployed_at=spec.deployed_at,
        )

    def get_policy(self, policy_id: str) -> PolicyRecord | None:
        return self._session.get(PolicyRecord, policy_id)

    def get_version(self, policy_id: str, version: int | None = None) -> PolicyVersionRecord | None:
        stmt = select(PolicyVersionRecord).where(PolicyVersionRecord.policy_id == policy_id)
        if version is not None:
            stmt = stmt.where(PolicyVersionRecord.version == version)
        else:
            stmt = stmt.order_by(PolicyVersionRecord.version.desc())
        return self._session.execute(stmt.limit(1)).scalar_one_or_none()

    def list_versions(self, policy_id: str) -> list[PolicyVersionRecord]:
        return list(
            self._session.execute(
                select(PolicyVersionRecord)
                .where(PolicyVersionRecord.policy_id == policy_id)
                .order_by(PolicyVersionRecord.version.desc())
            )
            .scalars()
            .all()
        )

    def list_policies(
        self,
        *,
        status: str | None = None,
        category: str | None = None,
        signal: str | None = None,
        target_service: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[PolicyRecord], int]:
        stmt = select(PolicyRecord)
        count_stmt = select(func.count()).select_from(PolicyRecord)
        if status:
            stmt = stmt.where(PolicyRecord.latest_status == status)
            count_stmt = count_stmt.where(PolicyRecord.latest_status == status)
        if category:
            stmt = stmt.where(PolicyRecord.category == category)
            count_stmt = count_stmt.where(PolicyRecord.category == category)
        if signal:
            stmt = stmt.where(PolicyRecord.signal == signal)
            count_stmt = count_stmt.where(PolicyRecord.signal == signal)
        if target_service:
            stmt = stmt.where(PolicyRecord.target_service == target_service)
            count_stmt = count_stmt.where(PolicyRecord.target_service == target_service)
        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(PolicyRecord.updated_at.desc()).limit(limit).offset(offset)
            )
            .scalars()
            .all()
        )
        return rows, total

    def update_version_state(
        self,
        *,
        policy_id: str,
        version: int,
        new_status: str,
        candidate_yaml: str | None = None,
        config_hash: str | None = None,
        baseline_config_hash: str | None = None,
        approved_at: datetime | None = None,
        deployed_at: datetime | None = None,
    ) -> None:
        ver = self.get_version(policy_id, version)
        pol = self.get_policy(policy_id)
        if ver is None or pol is None:
            raise KeyError(f"Policy {policy_id!r} v{version} not found.")
        now = _utc_now()
        ver.status = new_status
        ver.updated_at = now
        if candidate_yaml is not None:
            ver.candidate_yaml = candidate_yaml
        if config_hash is not None:
            ver.config_hash = config_hash
        if baseline_config_hash is not None:
            ver.baseline_config_hash = baseline_config_hash
        if approved_at is not None:
            ver.approved_at = approved_at
        if deployed_at is not None:
            ver.deployed_at = deployed_at
        if pol.current_version == version:
            pol.latest_status = new_status
            pol.updated_at = now
        self._session.flush()

    def save_validation(self, result: ValidationResult) -> PolicyValidationRecord:
        rec = PolicyValidationRecord(
            id=str(uuid.uuid4()),
            policy_id=result.policy_id,
            policy_version=result.version,
            status=result.status,
            official_collector_validated=result.official_collector_validated,
            candidate_config_hash=result.candidate_config_hash,
            baseline_config_hash=result.baseline_config_hash,
            health_evaluation_id=result.health_evaluation_id,
            result_json=result.model_dump(mode="json"),
            validated_at=result.validated_at,
            expires_at=result.expires_at,
        )
        self._session.add(rec)
        self._session.flush()
        return rec

    def get_latest_validation(self, policy_id: str, version: int) -> PolicyValidationRecord | None:
        return self._session.execute(
            select(PolicyValidationRecord)
            .where(
                PolicyValidationRecord.policy_id == policy_id,
                PolicyValidationRecord.policy_version == version,
            )
            .order_by(PolicyValidationRecord.validated_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def save_approval(self, binding: ApprovalBinding) -> PolicyApprovalRecord:
        rec = PolicyApprovalRecord(
            id=binding.approval_id,
            policy_id=binding.policy_id,
            policy_version=binding.policy_version,
            validation_id=binding.validation_id,
            candidate_config_hash=binding.candidate_config_hash,
            baseline_config_hash=binding.baseline_config_hash,
            approved_by=binding.approved_by,
            approval_reason=binding.approval_reason,
            approved_at=binding.approved_at,
            expires_at=binding.expires_at,
        )
        self._session.add(rec)
        self._session.flush()
        return rec

    def get_latest_approval(self, policy_id: str, version: int) -> PolicyApprovalRecord | None:
        return self._session.execute(
            select(PolicyApprovalRecord)
            .where(
                PolicyApprovalRecord.policy_id == policy_id,
                PolicyApprovalRecord.policy_version == version,
            )
            .order_by(PolicyApprovalRecord.approved_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def save_snapshot(
        self,
        *,
        snapshot_kind: str,
        config_hash: str,
        yaml_content: str,
        file_path: str | None = None,
        policy_id: str | None = None,
        policy_version: int | None = None,
    ) -> ConfigSnapshotRecord:
        rec = ConfigSnapshotRecord(
            id=str(uuid.uuid4()),
            snapshot_kind=snapshot_kind,
            config_hash=config_hash,
            file_path=file_path,
            yaml_content=yaml_content,
            policy_id=policy_id,
            policy_version=policy_version,
        )
        self._session.add(rec)
        self._session.flush()
        return rec

    def create_deployment(
        self,
        *,
        deployment_id: str,
        policy_id: str,
        policy_version: int,
        approval_id: str,
        status: str,
        deployment_mode: str,
        candidate_config_hash: str,
        baseline_config_hash: str,
        previous_active_hash: str | None,
        backup_snapshot_id: str | None,
        backup_file_path: str | None,
        staged_file_path: str | None,
        preflight_json: dict[str, Any],
        requested_by: str,
    ) -> PolicyDeploymentRecord:
        rec = PolicyDeploymentRecord(
            id=deployment_id,
            policy_id=policy_id,
            policy_version=policy_version,
            approval_id=approval_id,
            status=status,
            deployment_mode=deployment_mode,
            candidate_config_hash=candidate_config_hash,
            baseline_config_hash=baseline_config_hash,
            previous_active_hash=previous_active_hash,
            backup_snapshot_id=backup_snapshot_id,
            backup_file_path=backup_file_path,
            staged_file_path=staged_file_path,
            preflight_json=preflight_json,
            requested_by=requested_by,
        )
        self._session.add(rec)
        self._session.flush()
        return rec

    def get_deployment(self, deployment_id: str) -> PolicyDeploymentRecord | None:
        return self._session.get(PolicyDeploymentRecord, deployment_id)

    def get_active_or_pending_deployment(self) -> PolicyDeploymentRecord | None:
        return self._session.execute(
            select(PolicyDeploymentRecord)
            .where(PolicyDeploymentRecord.status.in_(["pending_operator", "applying"]))
            .order_by(PolicyDeploymentRecord.requested_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def get_latest_applied_deployment(self) -> PolicyDeploymentRecord | None:
        return self._session.execute(
            select(PolicyDeploymentRecord)
            .where(PolicyDeploymentRecord.status == "applied")
            .order_by(PolicyDeploymentRecord.completed_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def get_latest_deployment_any(self) -> PolicyDeploymentRecord | None:
        return self._session.execute(
            select(PolicyDeploymentRecord)
            .order_by(PolicyDeploymentRecord.requested_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def list_deployments(
        self, policy_id: str | None = None, limit: int = 50
    ) -> list[PolicyDeploymentRecord]:
        stmt = select(PolicyDeploymentRecord)
        if policy_id:
            stmt = stmt.where(PolicyDeploymentRecord.policy_id == policy_id)
        return list(
            self._session.execute(
                stmt.order_by(PolicyDeploymentRecord.requested_at.desc()).limit(limit)
            )
            .scalars()
            .all()
        )

    def create_rollback(
        self,
        *,
        policy_id: str,
        policy_version: int,
        deployment_id: str | None,
        trigger_type: str,
        reason: str,
        status: str,
        target_backup_hash: str,
        restored_config_hash: str | None,
        verification_json: dict[str, Any],
        actor: str,
    ) -> PolicyRollbackRecord:
        rec = PolicyRollbackRecord(
            id=str(uuid.uuid4()),
            policy_id=policy_id,
            policy_version=policy_version,
            deployment_id=deployment_id,
            trigger_type=trigger_type,
            reason=reason,
            status=status,
            target_backup_hash=target_backup_hash,
            restored_config_hash=restored_config_hash,
            verification_json=verification_json,
            actor=actor,
            completed_at=_utc_now() if status in {"rolled_back", "rollback_failed"} else None,
        )
        self._session.add(rec)
        self._session.flush()
        return rec

    def add_history_event(
        self,
        *,
        policy_id: str,
        policy_version: int,
        event_type: str,
        previous_status: str | None,
        new_status: str,
        actor: str,
        reason: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        rec = PolicyHistoryEventRecord(
            id=str(uuid.uuid4()),
            policy_id=policy_id,
            policy_version=policy_version,
            event_type=event_type,
            previous_status=previous_status,
            new_status=new_status,
            actor=actor,
            reason=reason,
            metadata_json=metadata or {},
        )
        self._session.add(rec)
        self._session.flush()

    def list_history_events(self, policy_id: str) -> list[PolicyHistoryEventRecord]:
        return list(
            self._session.execute(
                select(PolicyHistoryEventRecord)
                .where(PolicyHistoryEventRecord.policy_id == policy_id)
                .order_by(PolicyHistoryEventRecord.created_at.desc())
            )
            .scalars()
            .all()
        )

    def get_summary_counts(self) -> dict[str, Any]:
        rows = list(self._session.execute(select(PolicyRecord)).scalars().all())
        by_status: dict[str, int] = {}
        for r in rows:
            by_status[r.latest_status] = by_status.get(r.latest_status, 0) + 1
        pending_deps = int(
            self._session.execute(
                select(func.count())
                .select_from(PolicyDeploymentRecord)
                .where(PolicyDeploymentRecord.status.in_(["pending_operator", "applying"]))
            ).scalar_one()
        )
        failed_deps = int(
            self._session.execute(
                select(func.count())
                .select_from(PolicyDeploymentRecord)
                .where(PolicyDeploymentRecord.status == "deployment_failed")
            ).scalar_one()
        )
        rollback_count = int(
            self._session.execute(
                select(func.count()).select_from(PolicyRollbackRecord)
            ).scalar_one()
        )
        return {
            "total_policies": len(rows),
            "draft_policies": by_status.get("draft", 0),
            "validated_policies": by_status.get("validated", 0),
            "approved_policies": by_status.get("approved", 0),
            "applied_policies": by_status.get("applied", 0),
            "pending_deployments": pending_deps,
            "failed_deployments": failed_deps,
            "rollback_count": rollback_count,
            "by_status": by_status,
        }
