"""REST API endpoints for incident detection, timelines, evidence, and service health."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_incident_service
from app.intelligence.anomaly_detection.models import GovernorHealthContract
from app.schemas.incident import (
    DetectionEvaluationListResponse,
    DetectionEvaluationResponse,
    IncidentEvaluateRequest,
    IncidentListResponse,
    IncidentResponse,
    IncidentSummaryResponse,
    IncidentTimelineEventResponse,
    ServiceHealthListResponse,
    ServiceHealthResponse,
)
from app.services.incident_service import IncidentService

router = APIRouter(prefix="/incidents", tags=["Incidents & Anomaly Detection"])
services_health_router = APIRouter(prefix="/services", tags=["Service Health"])


@router.get("", response_model=IncidentListResponse, summary="List incidents")
async def list_incidents(
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
    service_id: Annotated[str | None, Query()] = None,
    severity: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    category: Annotated[str | None, Query()] = None,
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> IncidentListResponse:
    return await incident_service.list_incidents(
        service_id=service_id,
        severity=severity,
        lifecycle_state=state,
        category=category,
        start=start,
        end=end,
        limit=limit,
        offset=offset,
    )


@router.get("/active", response_model=IncidentListResponse, summary="List open/active incidents")
async def list_active_incidents(
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
) -> IncidentListResponse:
    return await incident_service.list_active_incidents()


@router.get("/summary", response_model=IncidentSummaryResponse, summary="Incident summary")
async def get_incident_summary(
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
) -> IncidentSummaryResponse:
    summary, _ = await incident_service.get_summary_and_governor_contract()
    return summary


@router.get(
    "/governor-contract",
    response_model=GovernorHealthContract,
    summary="Read-only health contract for future Budget Governor",
)
async def get_governor_contract(
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
) -> GovernorHealthContract:
    _, contract = await incident_service.get_summary_and_governor_contract()
    return contract


@router.get(
    "/evaluations",
    response_model=DetectionEvaluationListResponse,
    summary="List incident evaluation runs",
)
async def list_evaluations(
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DetectionEvaluationListResponse:
    return await incident_service.list_evaluations(limit=limit, offset=offset)


@router.post(
    "/evaluate",
    response_model=DetectionEvaluationResponse,
    summary="Run manual incident detection evaluation",
)
async def evaluate_incidents(
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
    payload: IncidentEvaluateRequest | None = None,
) -> DetectionEvaluationResponse:
    return await incident_service.evaluate_once(payload)


@router.get("/{incident_id}", response_model=IncidentResponse, summary="Get incident detail")
async def get_incident_detail(
    incident_id: str,
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
) -> IncidentResponse:
    return await incident_service.get_incident(incident_id)


@router.get(
    "/{incident_id}/timeline",
    response_model=list[IncidentTimelineEventResponse],
    summary="Get incident timeline events",
)
async def get_incident_timeline(
    incident_id: str,
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
) -> list[IncidentTimelineEventResponse]:
    return await incident_service.get_timeline(incident_id)


@router.get("/{incident_id}/evidence", summary="Get incident diagnostic evidence")
async def get_incident_evidence(
    incident_id: str,
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
) -> dict[str, Any]:
    return await incident_service.get_evidence(incident_id)


@services_health_router.get(
    "/health", response_model=ServiceHealthListResponse, summary="List service health states"
)
async def list_services_health(
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
) -> ServiceHealthListResponse:
    return await incident_service.list_service_health()


@services_health_router.get(
    "/{service_id:path}/health",
    response_model=ServiceHealthResponse,
    summary="Get service health state",
)
async def get_service_health(
    service_id: str,
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
) -> ServiceHealthResponse:
    return await incident_service.get_service_health(service_id)
