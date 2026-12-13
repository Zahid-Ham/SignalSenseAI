"""REST API endpoints for Policy Management, Dry-Run, Approval, Deployment, and Rollback."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.dependencies import get_policy_service
from app.policies.models import ConfigDiffResult, DryRunResult, ValidationResult
from app.schemas.policy import (
    ApplyPolicyRequest,
    ApprovePolicyRequest,
    ConfigurationStatusResponse,
    CreatePolicyRequest,
    CreatePolicyVersionRequest,
    PolicyDeploymentResponse,
    PolicyDetailResponse,
    PolicyListResponse,
    PolicySummaryResponse,
    ReconcileDeploymentRequest,
    RollbackPolicyRequest,
    ValidatePolicyRequest,
)
from app.services.policy_service import PolicyConflictError, PolicyService

router = APIRouter(prefix="/policies", tags=["policies"])
PolicyDep = Annotated[PolicyService, Depends(get_policy_service)]


@router.get("", response_model=PolicyListResponse)
def list_policies(
    service: PolicyDep,
    status_filter: str | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None),
    signal: str | None = Query(default=None),
    target_service: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return service.list_policies(
        status=status_filter,
        category=category,
        signal=signal,
        target_service=target_service,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=PolicyDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_policy(
    payload: CreatePolicyRequest,
    service: PolicyDep,
) -> dict[str, Any]:
    try:
        return await service.create_policy(
            recommendation_id=payload.recommendation_id,
            name=payload.name,
            description=payload.description,
            target_service=payload.target_service,
            parameters=payload.parameters,
            healthy_sampling_percentage=payload.healthy_sampling_percentage,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.get("/summary", response_model=PolicySummaryResponse)
def get_policy_summary(service: PolicyDep) -> dict[str, Any]:
    return service.get_summary()


@router.get("/active")
def get_active_policy(service: PolicyDep) -> dict[str, Any]:
    cfg = service.get_configuration_status()
    active_id = cfg.get("verified_active_policy_id")
    if not active_id:
        return {
            "active_policy": None,
            "current_policy_mode": cfg["current_policy_mode"],
            "active_config_hash": cfg["active_config_hash"],
            "drift_status": cfg["drift_status"],
        }
    return {
        "active_policy": service.get_policy_detail(
            active_id, version=cfg.get("verified_active_policy_version")
        ),
        "current_policy_mode": cfg["current_policy_mode"],
        "active_config_hash": cfg["active_config_hash"],
        "drift_status": cfg["drift_status"],
    }


@router.get("/configuration/status", response_model=ConfigurationStatusResponse)
def get_configuration_status(service: PolicyDep) -> dict[str, Any]:
    return service.get_configuration_status()


@router.get("/deployments/{deployment_id}", response_model=PolicyDeploymentResponse)
def get_deployment_status(deployment_id: str, service: PolicyDep) -> dict[str, Any]:
    try:
        return service.get_deployment(deployment_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/deployments/{deployment_id}/reconcile", response_model=PolicyDeploymentResponse)
def reconcile_deployment(
    deployment_id: str,
    payload: ReconcileDeploymentRequest,
    service: PolicyDep,
) -> dict[str, Any]:
    try:
        return service.reconcile_deployment(
            deployment_id=deployment_id,
            status=payload.status,
            runtime_verified=payload.runtime_verified,
            verification_details=payload.verification_details,
            error_message=payload.error_message,
            restored_config_hash=payload.restored_config_hash,
            actor=payload.actor,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{policy_id}", response_model=PolicyDetailResponse)
def get_policy_detail(
    policy_id: str,
    service: PolicyDep,
    version: int | None = Query(default=None, ge=1),
) -> dict[str, Any]:
    try:
        return service.get_policy_detail(policy_id, version=version)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{policy_id}/versions")
def list_policy_versions(policy_id: str, service: PolicyDep) -> dict[str, Any]:
    try:
        return {"policy_id": policy_id, "versions": service.list_versions(policy_id)}
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{policy_id}/versions", response_model=PolicyDetailResponse, status_code=201)
def create_policy_version(
    policy_id: str,
    payload: CreatePolicyVersionRequest,
    service: PolicyDep,
) -> dict[str, Any]:
    try:
        return service.create_new_version(
            policy_id=policy_id,
            parameters=payload.parameters,
            reason=payload.reason,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{policy_id}/validate", response_model=ValidationResult)
def validate_policy(
    policy_id: str,
    service: PolicyDep,
    payload: ValidatePolicyRequest | None = None,
    version: int | None = Query(default=None, ge=1),
) -> ValidationResult:
    req = payload or ValidatePolicyRequest()
    try:
        return service.validate_policy(
            policy_id=policy_id,
            version=version,
            run_official_collector=req.run_official_collector,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/{policy_id}/dry-run", response_model=DryRunResult)
def dry_run_policy(
    policy_id: str,
    service: PolicyDep,
    payload: ValidatePolicyRequest | None = None,
    version: int | None = Query(default=None, ge=1),
) -> DryRunResult:
    req = payload or ValidatePolicyRequest()
    try:
        return service.dry_run_policy(
            policy_id=policy_id,
            version=version,
            run_official_collector=req.run_official_collector,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{policy_id}/diff", response_model=ConfigDiffResult)
def get_policy_diff(
    policy_id: str,
    service: PolicyDep,
    version: int | None = Query(default=None, ge=1),
) -> ConfigDiffResult:
    try:
        return service.get_diff(policy_id, version=version)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{policy_id}/approve")
def approve_policy(
    policy_id: str,
    payload: ApprovePolicyRequest,
    service: PolicyDep,
    version: int | None = Query(default=None, ge=1),
) -> dict[str, Any]:
    try:
        binding = service.approve_policy(
            policy_id=policy_id,
            approved_by=payload.approved_by,
            approval_reason=payload.approval_reason,
            approval_ttl_hours=payload.approval_ttl_hours,
            version=version,
        )
        return binding.model_dump(mode="json")
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/{policy_id}/apply", response_model=PolicyDeploymentResponse)
def apply_policy(
    policy_id: str,
    service: PolicyDep,
    payload: ApplyPolicyRequest | None = None,
    version: int | None = Query(default=None, ge=1),
) -> dict[str, Any]:
    req = payload or ApplyPolicyRequest()
    try:
        return service.apply_policy(
            policy_id=policy_id,
            requested_by=req.requested_by,
            version=version,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PolicyConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/{policy_id}/rollback")
def rollback_policy(
    policy_id: str,
    payload: RollbackPolicyRequest,
    service: PolicyDep,
) -> dict[str, Any]:
    try:
        return service.rollback_policy(
            policy_id=policy_id,
            deployment_id=payload.deployment_id,
            reason=payload.reason,
            actor=payload.actor,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/{policy_id}/history")
def get_policy_history(policy_id: str, service: PolicyDep) -> dict[str, Any]:
    try:
        return {"policy_id": policy_id, "events": service.list_history(policy_id)}
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{policy_id}/deployments")
def list_policy_deployments(
    policy_id: str,
    service: PolicyDep,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    return {"policy_id": policy_id, "deployments": service.list_deployments(policy_id, limit)}
