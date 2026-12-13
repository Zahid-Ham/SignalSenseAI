"""REST API endpoints for the Incident-Aware Telemetry Budget Governor (Command 14)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.dependencies import get_governor_service
from app.schemas.governor import (
    AuthoriseProfileRequest,
    BudgetConfig,
    DisableGovernorRequest,
    EnableGovernorRequest,
    EvaluateGovernorRequest,
    ManualOverrideRequest,
    UpdateGovernorSettingsRequest,
)
from app.services.governor_service import GovernorService

router = APIRouter(prefix="/governor", tags=["governor"])
GovernorDep = Annotated[GovernorService, Depends(get_governor_service)]


@router.get("/status")
def get_governor_status(service: GovernorDep) -> dict[str, Any]:
    return service.get_status()


@router.get("/settings")
def get_governor_settings(service: GovernorDep) -> dict[str, Any]:
    return service.get_settings()


@router.put("/settings")
def update_governor_settings(
    payload: UpdateGovernorSettingsRequest,
    service: GovernorDep,
) -> dict[str, Any]:
    return service.update_settings(payload.model_dump(exclude_none=True))


@router.get("/budget")
def get_governor_budget(service: GovernorDep) -> dict[str, Any]:
    return service.get_budget()


@router.put("/budget")
def update_governor_budget(payload: BudgetConfig, service: GovernorDep) -> dict[str, Any]:
    return service.update_budget(payload)


@router.get("/profiles")
def list_governor_profiles(service: GovernorDep) -> dict[str, Any]:
    return service.list_profiles()


@router.post("/profiles/authorise")
def authorise_governor_profile(
    payload: AuthoriseProfileRequest,
    service: GovernorDep,
) -> dict[str, Any]:
    try:
        return service.authorise_profile(
            profile_id=payload.profile_id,
            policy_id=payload.policy_id,
            policy_version=payload.policy_version,
            authorised_by=payload.authorised_by,
            reason=payload.reason,
            ttl_hours=payload.ttl_hours,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.get("/decisions")
def list_governor_decisions(
    service: GovernorDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return service.list_decisions(limit=limit, offset=offset)


@router.get("/transitions")
def list_governor_transitions(
    service: GovernorDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return service.list_transitions(limit=limit, offset=offset)


@router.get("/transitions/{transition_id}")
def get_governor_transition(transition_id: str, service: GovernorDep) -> dict[str, Any]:
    try:
        return service.get_transition(transition_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/evaluate")
def evaluate_governor(
    service: GovernorDep,
    payload: EvaluateGovernorRequest | None = None,
) -> dict[str, Any]:
    req = payload or EvaluateGovernorRequest()
    try:
        return service.evaluate(execute_if_authorised=req.execute_if_authorised)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/enable")
def enable_governor(payload: EnableGovernorRequest, service: GovernorDep) -> dict[str, Any]:
    try:
        return service.enable(mode=payload.mode, actor=payload.actor, reason=payload.reason)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post("/disable")
def disable_governor(
    service: GovernorDep,
    payload: DisableGovernorRequest | None = None,
) -> dict[str, Any]:
    req = payload or DisableGovernorRequest()
    return service.disable(
        disable_behavior=req.disable_behavior,
        actor=req.actor,
        reason=req.reason,
    )


@router.post("/override")
def set_governor_override(
    payload: ManualOverrideRequest,
    service: GovernorDep,
) -> dict[str, Any]:
    return service.set_override(
        target_profile=payload.target_profile,
        actor=payload.actor,
        reason=payload.reason,
        duration_minutes=payload.duration_minutes,
    )


@router.post("/override/release")
def release_governor_override(service: GovernorDep) -> dict[str, Any]:
    return service.release_override()
