"""REST API endpoints for multi-signal telemetry waste analysis and persisted findings."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import get_analysis_service
from app.schemas.analysis import (
    AnalysisRunCreateRequest,
    AnalysisRunDetailResponse,
    AnalysisRunListResponse,
    WasteFindingListResponse,
    WasteFindingResponse,
)
from app.services.analysis_service import AnalysisService

router = APIRouter(prefix="/analysis", tags=["Waste Analysis"])


@router.post(
    "/runs",
    response_model=AnalysisRunDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Execute waste detection analysis",
    description=(
        "Runs bounded on-demand waste detection across Prometheus, Loki, and Tempo "
        "and persists the analysis run and explainable findings."
    ),
)
async def create_analysis_run(
    payload: AnalysisRunCreateRequest,
    analysis_service: Annotated[AnalysisService, Depends(get_analysis_service)],
) -> AnalysisRunDetailResponse:
    return await analysis_service.execute_run(payload)


@router.get(
    "/runs",
    response_model=AnalysisRunListResponse,
    summary="List analysis runs",
)
async def list_analysis_runs(
    analysis_service: Annotated[AnalysisService, Depends(get_analysis_service)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AnalysisRunListResponse:
    return await analysis_service.list_runs(status=status_filter, limit=limit, offset=offset)


@router.get(
    "/runs/{analysis_id}",
    response_model=AnalysisRunDetailResponse,
    summary="Get analysis run detail",
)
async def get_analysis_run(
    analysis_id: str,
    analysis_service: Annotated[AnalysisService, Depends(get_analysis_service)],
) -> AnalysisRunDetailResponse:
    return await analysis_service.get_run_detail(analysis_id)


@router.get(
    "/runs/{analysis_id}/findings",
    response_model=WasteFindingListResponse,
    summary="List findings for an analysis run",
)
async def list_run_findings(
    analysis_id: str,
    analysis_service: Annotated[AnalysisService, Depends(get_analysis_service)],
    service_id: Annotated[str | None, Query()] = None,
    signal: Annotated[str | None, Query()] = None,
    category: Annotated[str | None, Query()] = None,
    confidence: Annotated[str | None, Query()] = None,
    diagnostic_risk: Annotated[str | None, Query()] = None,
    protection_status: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WasteFindingListResponse:
    return await analysis_service.list_findings(
        analysis_run_id=analysis_id,
        service_id=service_id,
        signal_type=signal,
        finding_category=category,
        confidence=confidence,
        diagnostic_risk=diagnostic_risk,
        protection_status=protection_status,
        limit=limit,
        offset=offset,
        require_run_exists=True,
    )


@router.get(
    "/findings",
    response_model=WasteFindingListResponse,
    summary="List persisted waste findings",
)
async def list_findings(
    analysis_service: Annotated[AnalysisService, Depends(get_analysis_service)],
    analysis_id: Annotated[str | None, Query()] = None,
    service_id: Annotated[str | None, Query()] = None,
    signal: Annotated[str | None, Query()] = None,
    category: Annotated[str | None, Query()] = None,
    confidence: Annotated[str | None, Query()] = None,
    diagnostic_risk: Annotated[str | None, Query()] = None,
    protection_status: Annotated[str | None, Query()] = None,
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WasteFindingListResponse:
    return await analysis_service.list_findings(
        analysis_run_id=analysis_id,
        service_id=service_id,
        signal_type=signal,
        finding_category=category,
        confidence=confidence,
        diagnostic_risk=diagnostic_risk,
        protection_status=protection_status,
        created_after=start,
        created_before=end,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/findings/{finding_id}",
    response_model=WasteFindingResponse,
    summary="Get waste finding detail",
)
async def get_finding_detail(
    finding_id: str,
    analysis_service: Annotated[AnalysisService, Depends(get_analysis_service)],
) -> WasteFindingResponse:
    return await analysis_service.get_finding_detail(finding_id)
