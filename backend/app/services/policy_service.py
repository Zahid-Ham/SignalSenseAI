"""Service layer orchestrating policy lifecycle, validation, dry-run, approval, and rollback."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.policies.approval_manager import create_approval_binding
from app.policies.config_diff import build_config_diff
from app.policies.config_generator import CollectorConfigGenerator
from app.policies.config_registry import (
    ConfigRegistry,
    detect_configuration_drift,
)
from app.policies.deployment_manager import evaluate_deployment_preflight
from app.policies.models import (
    ApprovalBinding,
    ConfigDiffResult,
    DryRunResult,
    GovernorPolicyContract,
    PolicyConfigParams,
    PolicySpec,
    ValidationResult,
)
from app.policies.policy_manager import (
    convert_handoff_to_policy_draft,
    create_custom_policy_draft,
)
from app.policies.policy_state_machine import validate_policy_transition
from app.policies.policy_validator import (
    CollectorValidatorProtocol,
    PolicyValidator,
    SubprocessCollectorValidator,
)
from app.policies.rollback_manager import RollbackExecutorProtocol, RollbackManager
from app.repositories.incident_repository import IncidentRepository
from app.repositories.policy_repository import PolicyRepository
from app.services.audit_service import AuditService
from app.services.incident_service import IncidentService
from app.services.recommendation_service import RecommendationService


class PolicyConflictError(RuntimeError):
    """Raised when a policy operation conflicts with active lock, drift, or state."""


class PolicyService:
    """Coordinates policy persistence, validation, approval, restricted deployment, and rollback."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        audit_service: AuditService,
        recommendation_service: RecommendationService,
        incident_service: IncidentService,
        registry: ConfigRegistry | None = None,
        collector_validator: CollectorValidatorProtocol | None = None,
        deployment_executor: Any | None = None,
        rollback_executor: RollbackExecutorProtocol | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._audit = audit_service
        self._recommendations = recommendation_service
        self._incidents = incident_service
        self._registry = registry or ConfigRegistry(
            collector_dir=settings.resolved_otel_collector_generated_dir.parent
        )
        self._generator = CollectorConfigGenerator()
        self._validator = PolicyValidator(
            generator=self._generator,
            collector_validator=collector_validator or SubprocessCollectorValidator(),
        )
        self._deployment_executor = deployment_executor
        self._rollback_executor = rollback_executor

    def _get_health_snapshot(
        self,
    ) -> tuple[str | None, str, int, datetime | None, str | None, dict[str, Any]]:
        try:
            with self._session_factory() as session:
                inc_repo = IncidentRepository(session)
                latest_eval = inc_repo.get_latest_evaluation()
                snaps = inc_repo.get_latest_health_per_service()
                open_incs = inc_repo.list_open_incidents()
                states = {s.service_id: s.health_state for s in snaps}
                if not snaps:
                    global_state = "unknown"
                elif any(st == "incident" for st in states.values()) or open_incs:
                    global_state = "incident"
                elif any(st == "degraded" for st in states.values()):
                    global_state = "degraded"
                elif any(st == "recovering" for st in states.values()):
                    global_state = "recovering"
                elif any(st in {"unknown", "initialising"} for st in states.values()):
                    global_state = "unknown"
                else:
                    global_state = "healthy"
                eval_id = latest_eval.id if latest_eval else None
                eval_at = (
                    (latest_eval.completed_at or latest_eval.started_at)
                    if latest_eval
                    else (snaps[0].observed_at if snaps else None)
                )
                return (
                    global_state,
                    global_state,
                    len(open_incs),
                    eval_at,
                    eval_id,
                    {
                        "global_health_state": global_state,
                        "service_health_states": states,
                        "active_incident_count": len(open_incs),
                    },
                )
        except Exception:
            return None, "unknown", 0, None, None, {"global_health_state": "unknown"}

    def _service_health_for(
        self, target_service: str, contract_dict: dict[str, Any], global_state: str | None
    ) -> str | None:
        states = contract_dict.get("service_health_states") or {}
        if target_service in states:
            return str(states[target_service])
        for k, v in states.items():
            if k.endswith(f"/{target_service}") or target_service.endswith(f"/{k}"):
                return str(v)
        return global_state

    def _to_spec(self, pol: Any, ver: Any) -> PolicySpec:
        return PolicySpec(
            policy_id=pol.id,
            version=ver.version,
            name=pol.name,
            description=pol.description,
            category=pol.category,
            signal=pol.signal,
            target_service=pol.target_service,
            target_operation=pol.target_operation,
            recommendation_id=pol.recommendation_id,
            recommendation_version=pol.recommendation_version,
            evidence_references=ver.evidence_references_json,
            proposed_action=ver.proposed_action_json,
            parameters=PolicyConfigParams.model_validate(ver.parameters_json),
            protection_constraints=ver.protection_constraints_json,
            risk_assessment=ver.risk_assessment,
            estimated_impact=ver.estimated_impact_json,
            financial_assumptions=ver.financial_assumptions_json,
            required_health_conditions=ver.required_health_conditions_json,
            validation_requirements=ver.validation_requirements_json,
            approval_requirements=ver.approval_requirements_json,
            config_hash=ver.config_hash,
            baseline_config_hash=ver.baseline_config_hash,
            status=ver.status,
            created_at=ver.created_at,
            updated_at=ver.updated_at,
            approved_at=ver.approved_at,
            deployed_at=ver.deployed_at,
            rollback_requirements=ver.rollback_requirements_json,
            algorithm_version=ver.algorithm_version,
            schema_version=ver.schema_version,
        )

    async def create_policy(
        self,
        *,
        recommendation_id: str | None = None,
        name: str | None = None,
        description: str | None = None,
        target_service: str | None = None,
        parameters: PolicyConfigParams | None = None,
        healthy_sampling_percentage: float | None = None,
        actor: str = "local-operator",
    ) -> dict[str, Any]:
        baseline_hash = self._registry.get_baseline_hash()
        if recommendation_id:
            handoff = await self._recommendations.get_policy_handoff(recommendation_id)
            spec = convert_handoff_to_policy_draft(
                handoff=handoff,
                baseline_config_hash=baseline_hash,
                custom_name=name,
                healthy_sampling_percentage=healthy_sampling_percentage,
            )
        else:
            if not name or not description or not target_service or parameters is None:
                raise ValueError(
                    "Either recommendation_id or (name, description, target_service, "
                    "parameters) is required."
                )
            spec = create_custom_policy_draft(
                name=name,
                description=description,
                target_service=target_service,
                params=parameters,
                baseline_config_hash=baseline_hash,
            )

        with self._session_factory() as session:
            repo = PolicyRepository(session)
            repo.create_policy_and_version(spec)
            repo.add_history_event(
                policy_id=spec.policy_id,
                policy_version=spec.version,
                event_type="policy_created",
                previous_status=None,
                new_status="draft",
                actor=actor,
                reason="Created immutable draft policy version.",
                metadata={"recommendation_id": spec.recommendation_id},
            )
            self._audit.record(
                session,
                event_type="policy_created",
                actor=actor,
                entity_type="policy",
                entity_id=spec.policy_id,
                policy_id=spec.policy_id,
                policy_version=spec.version,
                outcome="success",
                summary=f"Created policy draft '{spec.name}' (v{spec.version}).",
                details={"category": spec.category, "target_service": spec.target_service},
            )
            session.commit()
        return self.get_policy_detail(spec.policy_id)

    def create_new_version(
        self,
        *,
        policy_id: str,
        parameters: PolicyConfigParams,
        reason: str,
        actor: str = "local-operator",
    ) -> dict[str, Any]:
        baseline_hash = self._registry.get_baseline_hash()
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            pol = repo.get_policy(policy_id)
            if pol is None:
                raise KeyError(f"Policy {policy_id!r} not found.")
            latest = repo.get_version(policy_id)
            if latest is None:
                raise KeyError(f"Policy {policy_id!r} has no versions.")
            new_ver_num = pol.current_version + 1
            now = datetime.now(UTC)
            spec = self._to_spec(pol, latest).model_copy(
                update={
                    "version": new_ver_num,
                    "parameters": parameters,
                    "config_hash": None,
                    "baseline_config_hash": baseline_hash,
                    "status": "draft",
                    "created_at": now,
                    "updated_at": now,
                    "approved_at": None,
                    "deployed_at": None,
                }
            )
            repo.create_new_version(spec)
            repo.add_history_event(
                policy_id=policy_id,
                policy_version=new_ver_num,
                event_type="policy_version_created",
                previous_status=latest.status,
                new_status="draft",
                actor=actor,
                reason=reason,
            )
            self._audit.record(
                session,
                event_type="policy_version_created",
                actor=actor,
                entity_type="policy",
                entity_id=policy_id,
                policy_id=policy_id,
                policy_version=new_ver_num,
                outcome="success",
                summary=f"Created new policy version v{new_ver_num} in draft state.",
                details={"reason": reason},
            )
            session.commit()
        return self.get_policy_detail(policy_id)

    def list_policies(
        self,
        *,
        status: str | None = None,
        category: str | None = None,
        signal: str | None = None,
        target_service: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            rows, total = repo.list_policies(
                status=status,
                category=category,
                signal=signal,
                target_service=target_service,
                limit=limit,
                offset=offset,
            )
            return {
                "items": [
                    {
                        "id": r.id,
                        "name": r.name,
                        "description": r.description,
                        "category": r.category,
                        "signal": r.signal,
                        "target_service": r.target_service,
                        "recommendation_id": r.recommendation_id,
                        "current_version": r.current_version,
                        "latest_status": r.latest_status,
                        "created_at": r.created_at,
                        "updated_at": r.updated_at,
                    }
                    for r in rows
                ],
                "total": total,
                "limit": limit,
                "offset": offset,
            }

    def get_policy_detail(self, policy_id: str, version: int | None = None) -> dict[str, Any]:
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            pol = repo.get_policy(policy_id)
            if pol is None:
                raise KeyError(f"Policy {policy_id!r} not found.")
            ver = repo.get_version(policy_id, version)
            if ver is None:
                raise KeyError(f"Policy {policy_id!r} version not found.")
            val_rec = repo.get_latest_validation(policy_id, ver.version)
            app_rec = repo.get_latest_approval(policy_id, ver.version)
            return {
                "id": pol.id,
                "name": pol.name,
                "description": pol.description,
                "category": pol.category,
                "signal": pol.signal,
                "target_service": pol.target_service,
                "target_operation": pol.target_operation,
                "recommendation_id": pol.recommendation_id,
                "recommendation_version": pol.recommendation_version,
                "current_version": pol.current_version,
                "latest_status": pol.latest_status,
                "created_at": pol.created_at,
                "updated_at": pol.updated_at,
                "active_version_detail": {
                    "policy_id": ver.policy_id,
                    "version": ver.version,
                    "status": ver.status,
                    "parameters": ver.parameters_json,
                    "protection_constraints": ver.protection_constraints_json,
                    "risk_assessment": ver.risk_assessment,
                    "estimated_impact": ver.estimated_impact_json,
                    "financial_assumptions": ver.financial_assumptions_json,
                    "required_health_conditions": ver.required_health_conditions_json,
                    "validation_requirements": ver.validation_requirements_json,
                    "approval_requirements": ver.approval_requirements_json,
                    "rollback_requirements": ver.rollback_requirements_json,
                    "config_hash": ver.config_hash,
                    "baseline_config_hash": ver.baseline_config_hash,
                    "algorithm_version": ver.algorithm_version,
                    "schema_version": ver.schema_version,
                    "created_at": ver.created_at,
                    "updated_at": ver.updated_at,
                    "approved_at": ver.approved_at,
                    "deployed_at": ver.deployed_at,
                },
                "latest_validation": (
                    ValidationResult.model_validate(val_rec.result_json) if val_rec else None
                ),
                "latest_approval": (
                    {
                        "approval_id": app_rec.id,
                        "policy_version": app_rec.policy_version,
                        "candidate_config_hash": app_rec.candidate_config_hash,
                        "approved_by": app_rec.approved_by,
                        "approval_reason": app_rec.approval_reason,
                        "approved_at": app_rec.approved_at,
                        "expires_at": app_rec.expires_at,
                    }
                    if app_rec
                    else None
                ),
            }

    def list_versions(self, policy_id: str) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            if repo.get_policy(policy_id) is None:
                raise KeyError(f"Policy {policy_id!r} not found.")
            return [
                {
                    "policy_id": v.policy_id,
                    "version": v.version,
                    "status": v.status,
                    "parameters": v.parameters_json,
                    "protection_constraints": v.protection_constraints_json,
                    "risk_assessment": v.risk_assessment,
                    "estimated_impact": v.estimated_impact_json,
                    "financial_assumptions": v.financial_assumptions_json,
                    "required_health_conditions": v.required_health_conditions_json,
                    "validation_requirements": v.validation_requirements_json,
                    "approval_requirements": v.approval_requirements_json,
                    "rollback_requirements": v.rollback_requirements_json,
                    "config_hash": v.config_hash,
                    "baseline_config_hash": v.baseline_config_hash,
                    "algorithm_version": v.algorithm_version,
                    "schema_version": v.schema_version,
                    "created_at": v.created_at,
                    "updated_at": v.updated_at,
                    "approved_at": v.approved_at,
                    "deployed_at": v.deployed_at,
                }
                for v in repo.list_versions(policy_id)
            ]

    def validate_policy(
        self,
        *,
        policy_id: str,
        version: int | None = None,
        run_official_collector: bool = False,
        actor: str = "local-operator",
    ) -> ValidationResult:
        baseline_yaml = self._registry.read_baseline_text()
        _, global_state, _, _, eval_id, contract_dict = self._get_health_snapshot()
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            pol = repo.get_policy(policy_id)
            ver = repo.get_version(policy_id, version)
            if pol is None or ver is None:
                raise KeyError(f"Policy {policy_id!r} not found.")
            spec = self._to_spec(pol, ver)
            svc_health = self._service_health_for(spec.target_service, contract_dict, global_state)
            result, candidate_yaml, _ = self._validator.validate(
                policy=spec,
                baseline_yaml_text=baseline_yaml,
                health_state=svc_health,
                health_evaluation_id=eval_id,
                evidence_fresh=True,
                run_official_collector=run_official_collector,
            )
            new_status = "validated" if result.status == "passed" else "validation_failed"
            validate_policy_transition(spec.status, new_status)  # type: ignore[arg-type]
            repo.save_validation(result)
            if candidate_yaml and result.candidate_config_hash:
                repo.save_snapshot(
                    snapshot_kind="candidate",
                    config_hash=result.candidate_config_hash,
                    yaml_content=candidate_yaml,
                    policy_id=policy_id,
                    policy_version=ver.version,
                )
            repo.update_version_state(
                policy_id=policy_id,
                version=ver.version,
                new_status=new_status,
                candidate_yaml=candidate_yaml,
                config_hash=result.candidate_config_hash,
                baseline_config_hash=result.baseline_config_hash,
            )
            repo.add_history_event(
                policy_id=policy_id,
                policy_version=ver.version,
                event_type="policy_validated",
                previous_status=spec.status,
                new_status=new_status,
                actor=actor,
                reason=(
                    f"Validation {result.status} "
                    f"(official_collector={result.official_collector_validated})."
                ),
                metadata={"candidate_config_hash": result.candidate_config_hash},
            )
            self._audit.record(
                session,
                event_type="policy_validated",
                actor=actor,
                entity_type="policy",
                entity_id=policy_id,
                policy_id=policy_id,
                policy_version=ver.version,
                outcome="success" if result.status == "passed" else "failed",
                summary=f"Policy v{ver.version} validation {result.status}.",
                details={"errors": result.errors, "candidate_hash": result.candidate_config_hash},
            )
            session.commit()
            return result

    def get_diff(self, policy_id: str, version: int | None = None) -> ConfigDiffResult:
        baseline_yaml = self._registry.read_baseline_text()
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            pol = repo.get_policy(policy_id)
            ver = repo.get_version(policy_id, version)
            if pol is None or ver is None:
                raise KeyError(f"Policy {policy_id!r} not found.")
            spec = self._to_spec(pol, ver)
            cand_yaml = ver.candidate_yaml
            if not cand_yaml:
                cand_yaml, _, _ = self._generator.generate(
                    baseline_yaml_text=baseline_yaml,
                    params=spec.parameters,
                )
            return build_config_diff(
                policy=spec,
                baseline_yaml_text=baseline_yaml,
                candidate_yaml_text=cand_yaml,
            )

    def dry_run_policy(
        self,
        *,
        policy_id: str,
        version: int | None = None,
        run_official_collector: bool = False,
        actor: str = "local-operator",
    ) -> DryRunResult:
        active_before = self._registry.get_active_hash() or ""
        baseline_yaml = self._registry.read_baseline_text()
        _, global_state, _, _, eval_id, contract_dict = self._get_health_snapshot()
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            pol = repo.get_policy(policy_id)
            ver = repo.get_version(policy_id, version)
            if pol is None or ver is None:
                raise KeyError(f"Policy {policy_id!r} not found.")
            spec = self._to_spec(pol, ver)
            svc_health = self._service_health_for(spec.target_service, contract_dict, global_state)
            validation, cand_yaml, _ = self._validator.validate(
                policy=spec,
                baseline_yaml_text=baseline_yaml,
                health_state=svc_health,
                health_evaluation_id=eval_id,
                evidence_fresh=True,
                run_official_collector=run_official_collector,
            )
            diff = build_config_diff(
                policy=spec,
                baseline_yaml_text=baseline_yaml,
                candidate_yaml_text=cand_yaml or baseline_yaml,
            )
            active_after = self._registry.get_active_hash() or ""
            self._audit.record(
                session,
                event_type="policy_dry_run",
                actor=actor,
                entity_type="policy",
                entity_id=policy_id,
                policy_id=policy_id,
                policy_version=ver.version,
                outcome="success" if validation.status == "passed" else "failed",
                summary="Executed non-mutating dry-run validation and diff preview.",
                details={
                    "active_hash_before": active_before,
                    "active_hash_after": active_after,
                    "candidate_hash": validation.candidate_config_hash,
                },
            )
            session.commit()
            return DryRunResult(
                policy_id=policy_id,
                version=ver.version,
                validation=validation,
                diff=diff,
                estimated_impact=spec.estimated_impact,
                deployment_prerequisites=[
                    "Explicit operator approval bound to candidate_config_hash",
                    "Fresh healthy service health evidence (no active incidents)",
                    "In-sync active Collector configuration (no external drift)",
                ],
                active_config_hash_before=active_before,
                active_config_hash_after=active_after,
                dry_run_non_mutating_verified=(active_before == active_after),
            )

    def approve_policy(
        self,
        *,
        policy_id: str,
        approved_by: str,
        approval_reason: str,
        approval_ttl_hours: int = 24,
        version: int | None = None,
    ) -> ApprovalBinding:
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            pol = repo.get_policy(policy_id)
            ver = repo.get_version(policy_id, version)
            if pol is None or ver is None:
                raise KeyError(f"Policy {policy_id!r} not found.")
            spec = self._to_spec(pol, ver)
            val_rec = repo.get_latest_validation(policy_id, ver.version)
            if val_rec is None:
                raise ValueError("Policy must be validated before approval.")
            val_result = ValidationResult.model_validate(val_rec.result_json)
            binding = create_approval_binding(
                policy=spec,
                validation=val_result,
                validation_id=val_rec.id,
                approved_by=approved_by,
                approval_reason=approval_reason,
                approval_ttl_hours=approval_ttl_hours,
            )
            validate_policy_transition(spec.status, "approved")
            repo.save_approval(binding)
            repo.update_version_state(
                policy_id=policy_id,
                version=ver.version,
                new_status="approved",
                approved_at=binding.approved_at,
            )
            repo.add_history_event(
                policy_id=policy_id,
                policy_version=ver.version,
                event_type="policy_approved",
                previous_status=spec.status,
                new_status="approved",
                actor=approved_by,
                reason=approval_reason,
                metadata={"candidate_config_hash": binding.candidate_config_hash},
            )
            self._audit.record(
                session,
                event_type="policy_approved",
                actor=approved_by,
                entity_type="policy",
                entity_id=policy_id,
                policy_id=policy_id,
                policy_version=ver.version,
                outcome="success",
                summary=(
                    f"Approved policy v{ver.version} bound to hash "
                    f"{binding.candidate_config_hash[:12]}."
                ),
                details={"approval_id": binding.approval_id, "reason": approval_reason},
            )
            session.commit()
            return binding

    def apply_policy(
        self,
        *,
        policy_id: str,
        requested_by: str = "local-operator",
        version: int | None = None,
    ) -> dict[str, Any]:
        _, global_state, active_inc_count, eval_at, _, contract_dict = self._get_health_snapshot()
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            if repo.get_active_or_pending_deployment() is not None:
                raise PolicyConflictError(
                    "Another policy deployment is already pending or in progress."
                )
            pol = repo.get_policy(policy_id)
            ver = repo.get_version(policy_id, version)
            if pol is None or ver is None:
                raise KeyError(f"Policy {policy_id!r} not found.")
            spec = self._to_spec(pol, ver)
            app_rec = repo.get_latest_approval(policy_id, ver.version)
            approval = (
                ApprovalBinding(
                    approval_id=app_rec.id,
                    policy_id=app_rec.policy_id,
                    policy_version=app_rec.policy_version,
                    candidate_config_hash=app_rec.candidate_config_hash,
                    baseline_config_hash=app_rec.baseline_config_hash,
                    validation_id=app_rec.validation_id,
                    approved_by=app_rec.approved_by,
                    approval_reason=app_rec.approval_reason,
                    approved_at=app_rec.approved_at,
                    expires_at=app_rec.expires_at,
                )
                if app_rec
                else None
            )
            latest_applied = repo.get_latest_applied_deployment()
            expected_active = latest_applied.candidate_config_hash if latest_applied else None
            runtime_verified = bool(latest_applied.runtime_verified) if latest_applied else True
            svc_health = self._service_health_for(spec.target_service, contract_dict, global_state)
            preflight = evaluate_deployment_preflight(
                policy=spec,
                approval=approval,
                registry=self._registry,
                expected_active_hash=expected_active,
                runtime_verified=runtime_verified,
                health_state=svc_health,
                global_health_state=global_state,
                active_incident_count=active_inc_count,
                health_evaluated_at=eval_at,
            )
            if not preflight.passed:
                self._audit.record(
                    session,
                    event_type="deployment_rejected",
                    actor=requested_by,
                    entity_type="policy",
                    entity_id=policy_id,
                    policy_id=policy_id,
                    policy_version=ver.version,
                    outcome="rejected",
                    summary="Deployment preflight checks failed.",
                    details={"reasons": preflight.reasons},
                )
                session.commit()
                raise PolicyConflictError("; ".join(preflight.reasons))

            assert approval is not None and ver.candidate_yaml is not None
            deployment_id = str(uuid.uuid4())
            staged_path, staged_hash = self._registry.stage_candidate(
                f"{policy_id}_v{ver.version}.yaml", ver.candidate_yaml
            )
            if staged_hash != approval.candidate_config_hash:
                raise PolicyConflictError("Staged candidate hash does not match approval hash.")
            backup_path, backup_hash = self._registry.create_backup(
                f"pre_{policy_id[:8]}_v{ver.version}"
            )
            backup_snap = repo.save_snapshot(
                snapshot_kind="backup",
                config_hash=backup_hash,
                file_path=str(backup_path),
                yaml_content=backup_path.read_text(encoding="utf-8"),
                policy_id=policy_id,
                policy_version=ver.version,
            )
            manifest = {
                "deployment_id": deployment_id,
                "policy_id": policy_id,
                "policy_version": ver.version,
                "approval_id": approval.approval_id,
                "candidate_config_hash": staged_hash,
                "baseline_config_hash": approval.baseline_config_hash,
                "previous_active_hash": preflight.active_config_hash,
                "staged_file_path": str(staged_path),
                "backup_file_path": str(backup_path),
                "backup_hash": backup_hash,
                "requested_by": requested_by,
                "requested_at": datetime.now(UTC).isoformat(),
            }
            self._registry.write_deployment_request(deployment_id, json.dumps(manifest, indent=2))
            repo.create_deployment(
                deployment_id=deployment_id,
                policy_id=policy_id,
                policy_version=ver.version,
                approval_id=approval.approval_id,
                status="pending_operator",
                deployment_mode="restricted_operator",
                candidate_config_hash=staged_hash,
                baseline_config_hash=approval.baseline_config_hash,
                previous_active_hash=preflight.active_config_hash,
                backup_snapshot_id=backup_snap.id,
                backup_file_path=str(backup_path),
                staged_file_path=str(staged_path),
                preflight_json=preflight.model_dump(mode="json"),
                requested_by=requested_by,
            )
            validate_policy_transition(spec.status, "applying")
            repo.update_version_state(
                policy_id=policy_id,
                version=ver.version,
                new_status="applying",
            )
            repo.add_history_event(
                policy_id=policy_id,
                policy_version=ver.version,
                event_type="deployment_requested",
                previous_status=spec.status,
                new_status="applying",
                actor=requested_by,
                reason=(
                    "Preflight passed; staged candidate and created operator deployment request."
                ),
                metadata={"deployment_id": deployment_id, "backup_hash": backup_hash},
            )
            self._audit.record(
                session,
                event_type="deployment_requested",
                actor=requested_by,
                entity_type="deployment",
                entity_id=deployment_id,
                policy_id=policy_id,
                policy_version=ver.version,
                deployment_id=deployment_id,
                outcome="pending_operator",
                summary=(
                    f"Staged deployment {deployment_id} awaiting restricted operator execution."
                ),
                details={"staged_hash": staged_hash, "backup_hash": backup_hash},
            )
            session.commit()

        # If an isolated test executor is injected, run it immediately and reconcile
        if self._deployment_executor is not None:
            ok, details = self._deployment_executor.activate_and_verify(
                candidate_yaml_path=str(staged_path),
                expected_hash=staged_hash,
            )
            if ok:
                return self.reconcile_deployment(
                    deployment_id=deployment_id,
                    status="applied",
                    runtime_verified=True,
                    verification_details=details,
                    actor=requested_by,
                )
            # Trigger automatic rollback on failure
            rb_ok = False
            rb_hash = None
            rb_details: dict[str, Any] = {}
            if self._rollback_executor is not None:
                rb = RollbackManager(self._registry)
                rb_ok, rb_hash, rb_details = rb.execute_rollback(
                    backup_path=Path(backup_path),
                    expected_backup_hash=backup_hash,
                    executor=self._rollback_executor,
                )
            return self.reconcile_deployment(
                deployment_id=deployment_id,
                status="rolled_back" if rb_ok else "rollback_failed",
                runtime_verified=False,
                verification_details={"failure": details, "rollback": rb_details},
                error_message=str(
                    details.get("error") or "Deployment activation/verification failed."
                ),
                restored_config_hash=rb_hash,
                actor="auto-rollback",
            )

        return self.get_deployment(deployment_id)

    def reconcile_deployment(
        self,
        *,
        deployment_id: str,
        status: str,
        runtime_verified: bool,
        verification_details: dict[str, Any] | None = None,
        error_message: str | None = None,
        restored_config_hash: str | None = None,
        actor: str = "local-operator",
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            dep = repo.get_deployment(deployment_id)
            if dep is None:
                raise KeyError(f"Deployment {deployment_id!r} not found.")
            pol = repo.get_policy(dep.policy_id)
            ver = repo.get_version(dep.policy_id, dep.policy_version)
            if pol is None or ver is None:
                raise KeyError("Associated policy not found.")
            now = datetime.now(UTC)
            dep.status = status
            dep.runtime_verified = runtime_verified
            dep.verification_json = verification_details or {}
            dep.error_message = error_message
            dep.completed_at = now

            if status == "applied":
                target_pol_status = "applied"
                repo.update_version_state(
                    policy_id=dep.policy_id,
                    version=dep.policy_version,
                    new_status=target_pol_status,
                    deployed_at=now,
                )
            elif status in {"rolled_back", "rollback_failed"}:
                target_pol_status = status
                repo.update_version_state(
                    policy_id=dep.policy_id,
                    version=dep.policy_version,
                    new_status=target_pol_status,
                )
                repo.create_rollback(
                    policy_id=dep.policy_id,
                    policy_version=dep.policy_version,
                    deployment_id=dep.id,
                    trigger_type="automatic" if actor == "auto-rollback" else "manual",
                    reason=error_message or "Operator rollback executed.",
                    status=status,
                    target_backup_hash=dep.previous_active_hash or dep.baseline_config_hash,
                    restored_config_hash=restored_config_hash,
                    verification_json=verification_details or {},
                    actor=actor,
                )
            else:
                target_pol_status = "deployment_failed"
                repo.update_version_state(
                    policy_id=dep.policy_id,
                    version=dep.policy_version,
                    new_status=target_pol_status,
                )

            repo.add_history_event(
                policy_id=dep.policy_id,
                policy_version=dep.policy_version,
                event_type=f"deployment_{status}",
                previous_status=ver.status,
                new_status=target_pol_status,
                actor=actor,
                reason=error_message or f"Deployment reconciled as {status}.",
                metadata={"deployment_id": dep.id, "runtime_verified": runtime_verified},
            )
            self._audit.record(
                session,
                event_type=f"deployment_{status}",
                actor=actor,
                entity_type="deployment",
                entity_id=dep.id,
                policy_id=dep.policy_id,
                policy_version=dep.policy_version,
                deployment_id=dep.id,
                outcome="success" if status in {"applied", "rolled_back"} else "failed",
                summary=f"Deployment {dep.id} reconciled as {status}.",
                details={"error": error_message, "restored_hash": restored_config_hash},
            )
            session.commit()
        return self.get_deployment(deployment_id)

    def rollback_policy(
        self,
        *,
        policy_id: str,
        deployment_id: str | None = None,
        reason: str,
        actor: str = "local-operator",
    ) -> dict[str, Any]:
        """Request or execute manual rollback (never blocked by active incidents)."""
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            pol = repo.get_policy(policy_id)
            if pol is None:
                raise KeyError(f"Policy {policy_id!r} not found.")
            dep = (
                repo.get_deployment(deployment_id)
                if deployment_id
                else repo.get_latest_applied_deployment()
            )
            if dep is None or dep.policy_id != policy_id:
                raise KeyError("No matching applied deployment found to roll back.")
            if not dep.backup_file_path:
                raise ValueError("Deployment has no verified backup path.")
            backup_path = Path(dep.backup_file_path)
            target_hash = dep.previous_active_hash or dep.baseline_config_hash

            if self._rollback_executor is not None:
                rb_mgr = RollbackManager(self._registry)
                rb_ok, rb_hash, rb_details = rb_mgr.execute_rollback(
                    backup_path=backup_path,
                    expected_backup_hash=target_hash,
                    executor=self._rollback_executor,
                )
                rb_status = "rolled_back" if rb_ok else "rollback_failed"
                dep.status = rb_status
                dep.runtime_verified = rb_ok
                dep.completed_at = datetime.now(UTC)
                repo.update_version_state(
                    policy_id=policy_id,
                    version=dep.policy_version,
                    new_status=rb_status,
                )
                rb_rec = repo.create_rollback(
                    policy_id=policy_id,
                    policy_version=dep.policy_version,
                    deployment_id=dep.id,
                    trigger_type="manual",
                    reason=reason,
                    status=rb_status,
                    target_backup_hash=target_hash,
                    restored_config_hash=rb_hash,
                    verification_json=rb_details,
                    actor=actor,
                )
                self._audit.record(
                    session,
                    event_type="manual_rollback",
                    actor=actor,
                    entity_type="rollback",
                    entity_id=rb_rec.id,
                    policy_id=policy_id,
                    policy_version=dep.policy_version,
                    deployment_id=dep.id,
                    outcome="success" if rb_ok else "failed",
                    summary=f"Manual rollback {rb_status}: {reason}",
                    details={"restored_hash": rb_hash},
                )
                session.commit()
                return {
                    "rollback_id": rb_rec.id,
                    "deployment_id": dep.id,
                    "status": rb_status,
                    "restored_config_hash": rb_hash,
                    "operator_command": None,
                }

            rb_rec = repo.create_rollback(
                policy_id=policy_id,
                policy_version=dep.policy_version,
                deployment_id=dep.id,
                trigger_type="manual",
                reason=reason,
                status="rollback_pending",
                target_backup_hash=target_hash,
                restored_config_hash=None,
                verification_json={},
                actor=actor,
            )
            repo.update_version_state(
                policy_id=policy_id,
                version=dep.policy_version,
                new_status="rollback_pending",
            )
            self._audit.record(
                session,
                event_type="manual_rollback_requested",
                actor=actor,
                entity_type="rollback",
                entity_id=rb_rec.id,
                policy_id=policy_id,
                policy_version=dep.policy_version,
                deployment_id=dep.id,
                outcome="rollback_pending",
                summary=f"Manual rollback requested: {reason}",
                details={"target_backup_hash": target_hash},
            )
            session.commit()
            return {
                "rollback_id": rb_rec.id,
                "deployment_id": dep.id,
                "status": "rollback_pending",
                "restored_config_hash": None,
                "operator_command": (
                    f".\\backend\\.venv\\Scripts\\python.exe scripts/rollback_policy.py "
                    f"--deployment-id {dep.id}"
                ),
            }

    def get_deployment(self, deployment_id: str) -> dict[str, Any]:
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            dep = repo.get_deployment(deployment_id)
            if dep is None:
                raise KeyError(f"Deployment {deployment_id!r} not found.")
            return self._dep_to_dict(dep)

    def list_deployments(
        self, policy_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            return [self._dep_to_dict(d) for d in repo.list_deployments(policy_id, limit)]

    def list_history(self, policy_id: str) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            if repo.get_policy(policy_id) is None:
                raise KeyError(f"Policy {policy_id!r} not found.")
            return [
                {
                    "id": e.id,
                    "policy_id": e.policy_id,
                    "policy_version": e.policy_version,
                    "event_type": e.event_type,
                    "previous_status": e.previous_status,
                    "new_status": e.new_status,
                    "actor": e.actor,
                    "reason": e.reason,
                    "metadata": e.metadata_json,
                    "created_at": e.created_at,
                }
                for e in repo.list_history_events(policy_id)
            ]

    def _dep_to_dict(self, dep: Any) -> dict[str, Any]:
        return {
            "id": dep.id,
            "policy_id": dep.policy_id,
            "policy_version": dep.policy_version,
            "approval_id": dep.approval_id,
            "status": dep.status,
            "deployment_mode": dep.deployment_mode,
            "candidate_config_hash": dep.candidate_config_hash,
            "baseline_config_hash": dep.baseline_config_hash,
            "previous_active_hash": dep.previous_active_hash,
            "backup_file_path": dep.backup_file_path,
            "staged_file_path": dep.staged_file_path,
            "preflight": dep.preflight_json,
            "verification": dep.verification_json,
            "runtime_verified": dep.runtime_verified,
            "error_message": dep.error_message,
            "requested_by": dep.requested_by,
            "requested_at": dep.requested_at,
            "completed_at": dep.completed_at,
            "operator_command": (
                ".\\backend\\.venv\\Scripts\\python.exe scripts/apply_policy.py "
                f"--deployment-id {dep.id}"
                if dep.status == "pending_operator"
                else None
            ),
        }

    def get_configuration_status(self) -> dict[str, Any]:
        baseline_hash = self._registry.get_baseline_hash()
        _, _, _, _, _, contract_dict = self._get_health_snapshot()
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            latest_applied = repo.get_latest_applied_deployment()
            latest_any = repo.get_latest_deployment_any()
            expected_hash = (
                latest_applied.candidate_config_hash if latest_applied else baseline_hash
            )
            runtime_verified = bool(latest_applied.runtime_verified) if latest_applied else True
            drift_status, actual_hash, drift_msg = detect_configuration_drift(
                registry=self._registry,
                expected_active_hash=expected_hash,
                runtime_verified=runtime_verified,
            )
            approved_rows, _ = repo.list_policies(status="approved", limit=50)
            approved_list = [
                {
                    "policy_id": p.id,
                    "version": p.current_version,
                    "category": p.category,
                    "target_service": p.target_service,
                }
                for p in approved_rows
            ]
            mode = (
                "healthy_optimised"
                if latest_applied and drift_status == "in_sync"
                else "baseline"
                if actual_hash == baseline_hash
                else "custom_policy"
            )
            gov = GovernorPolicyContract(
                verified_active_policy_id=latest_applied.policy_id if latest_applied else None,
                verified_active_policy_version=latest_applied.policy_version
                if latest_applied
                else None,
                current_policy_mode=mode,  # type: ignore[arg-type]
                approved_policy_versions=approved_list,
                baseline_config_hash=baseline_hash,
                active_config_hash=actual_hash,
                known_good_rollback_hash=(
                    latest_applied.previous_active_hash if latest_applied else baseline_hash
                ),
                deployment_readiness=(drift_status == "in_sync" and not self._registry.is_locked()),
                deployment_lock_active=self._registry.is_locked(),
                drift_status=drift_status,
                last_deployment_outcome=latest_any.status if latest_any else None,
                policy_protection_constraints=[
                    "Operational metrics preserved unsampled",
                    "WARN/ERROR/audit logs preserved",
                    "Error/slow/business-decline traces preserved",
                ],
                health_evidence=contract_dict,
                profiles={
                    "baseline": {"config_hash": baseline_hash, "mode": "baseline_preservation"},
                    "healthy": {"approved_candidates": len(approved_list)},
                    "incident": {
                        "priority": "diagnostic_visibility_preservation",
                        "rollback_target": baseline_hash,
                    },
                },
                operational_limitations=[
                    "Collector config activation requires container restart; brief in-flight "
                    "buffering loss possible.",
                    "Automatic incident-aware switching is disabled until Command 14.",
                ],
                generated_at=datetime.now(UTC),
            )
            return {
                "baseline_config_hash": baseline_hash,
                "active_config_hash": actual_hash,
                "drift_status": drift_status,
                "drift_message": drift_msg,
                "deployment_lock_active": self._registry.is_locked(),
                "verified_active_policy_id": latest_applied.policy_id if latest_applied else None,
                "verified_active_policy_version": latest_applied.policy_version
                if latest_applied
                else None,
                "last_deployment_at": latest_any.completed_at or latest_any.requested_at
                if latest_any
                else None,
                "last_deployment_outcome": latest_any.status if latest_any else None,
                "current_policy_mode": mode,
                "governor_contract": gov.model_dump(mode="json"),
            }

    def get_summary(self) -> dict[str, Any]:
        with self._session_factory() as session:
            repo = PolicyRepository(session)
            counts = repo.get_summary_counts()
        cfg_status = self.get_configuration_status()
        warnings: list[str] = []
        if cfg_status["drift_status"] == "drift_detected":
            warnings.append(cfg_status["drift_message"])
        return {
            **counts,
            "active_config_hash": cfg_status["active_config_hash"],
            "configuration_verification_status": (
                "verified"
                if cfg_status["drift_status"] == "in_sync"
                else cfg_status["drift_status"]
            ),
            "configuration_drift_status": cfg_status["drift_status"],
            "last_deployment_at": cfg_status["last_deployment_at"],
            "current_policy_mode": cfg_status["current_policy_mode"],
            "warnings": warnings,
        }
