"""Logs query and summary API endpoints."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_app_settings, get_telemetry_service
from app.core.config import Settings
from app.schemas.telemetry import LogsQueryResponse, LogSummaryResponse
from app.services.telemetry_service import TelemetryService, resolve_time_window

router = APIRouter(prefix="/telemetry/logs", tags=["Logs"])


@router.get("", response_model=LogsQueryResponse, summary="Query logs")
async def query_logs(
    telemetry: Annotated[TelemetryService, Depends(get_telemetry_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    service_namespace: Annotated[str | None, Query()] = None,
    service_name: Annotated[str | None, Query()] = None,
    severity: Annotated[str | None, Query()] = None,
    search_text: Annotated[str | None, Query()] = None,
    trace_id: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=2000)] = 50,
    window: Annotated[str, Query()] = "15m",
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
) -> LogsQueryResponse:
    start_utc, end_utc, _ = resolve_time_window(
        window=window, start=start, end=end, settings=settings
    )
    return await telemetry.query_logs(
        start=start_utc,
        end=end_utc,
        service_namespace=service_namespace,
        service_name=service_name,
        severity=severity,
        search_text=search_text,
        trace_id=trace_id,
        limit=limit,
    )


@router.get("/summary", response_model=LogSummaryResponse, summary="Log volume summary")
async def get_logs_summary(
    telemetry: Annotated[TelemetryService, Depends(get_telemetry_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    service_namespace: Annotated[str | None, Query()] = None,
    service_name: Annotated[str | None, Query()] = None,
    window: Annotated[str, Query()] = "15m",
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
) -> LogSummaryResponse:
    start_utc, end_utc, _ = resolve_time_window(
        window=window, start=start, end=end, settings=settings
    )
    return await telemetry.get_logs_summary(
        start=start_utc,
        end=end_utc,
        service_namespace=service_namespace,
        service_name=service_name,
    )
