"""Distributed trace search and detail API endpoints."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_app_settings, get_telemetry_service
from app.core.config import Settings
from app.schemas.telemetry import TraceDetailResponse, TracesSearchResponse
from app.services.telemetry_service import TelemetryService, resolve_time_window

router = APIRouter(prefix="/telemetry/traces", tags=["Traces"])


@router.get("", response_model=TracesSearchResponse, summary="Search traces")
async def search_traces(
    telemetry: Annotated[TelemetryService, Depends(get_telemetry_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    service_name: Annotated[str | None, Query()] = None,
    service_namespace: Annotated[str | None, Query()] = None,
    min_duration_ms: Annotated[int | None, Query(ge=0)] = None,
    error_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 20,
    window: Annotated[str, Query()] = "15m",
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
) -> TracesSearchResponse:
    start_utc, end_utc, _ = resolve_time_window(
        window=window, start=start, end=end, settings=settings
    )
    return await telemetry.search_traces(
        start=start_utc,
        end=end_utc,
        service_name=service_name,
        service_namespace=service_namespace,
        min_duration_ms=min_duration_ms,
        error_only=error_only,
        limit=limit,
    )


@router.get("/{trace_id}", response_model=TraceDetailResponse, summary="Get trace detail")
async def get_trace_detail(
    trace_id: str,
    telemetry: Annotated[TelemetryService, Depends(get_telemetry_service)],
) -> TraceDetailResponse:
    return await telemetry.get_trace_detail(trace_id)
