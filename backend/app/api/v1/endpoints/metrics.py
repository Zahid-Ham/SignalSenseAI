"""Metrics, Collector, and telemetry source status API endpoints."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_app_settings, get_telemetry_service
from app.core.config import Settings
from app.schemas.telemetry import (
    CollectorStatsResponse,
    MetricLabelsResponse,
    MetricMetadataResponse,
    MetricSeriesListResponse,
    MetricsQueryResponse,
    TelemetrySourcesResponse,
)
from app.services.telemetry_service import TelemetryService, resolve_time_window

router = APIRouter(prefix="/telemetry", tags=["Metrics & Sources"])


@router.get("/metrics", response_model=MetricsQueryResponse, summary="Query metrics")
async def query_metrics(
    telemetry: Annotated[TelemetryService, Depends(get_telemetry_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    metric_name: Annotated[str, Query()] = "demo_http_requests_total",
    service_name: Annotated[str | None, Query()] = None,
    service_namespace: Annotated[str | None, Query()] = None,
    window: Annotated[str, Query()] = "15m",
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
    step_seconds: Annotated[int | None, Query()] = None,
    range_query: Annotated[bool, Query()] = False,
) -> MetricsQueryResponse:
    start_utc, end_utc, step = resolve_time_window(
        window=window, start=start, end=end, step_seconds=step_seconds, settings=settings
    )
    return await telemetry.query_metrics(
        metric_name=metric_name,
        service_name=service_name,
        service_namespace=service_namespace,
        start=start_utc,
        end=end_utc,
        step_seconds=step,
        range_query=range_query,
    )


@router.get("/metrics/metadata", response_model=MetricMetadataResponse, summary="Metric metadata")
async def get_metric_metadata(
    telemetry: Annotated[TelemetryService, Depends(get_telemetry_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    metric_name: Annotated[str | None, Query()] = None,
    window: Annotated[str, Query()] = "15m",
) -> MetricMetadataResponse:
    start_utc, end_utc, _ = resolve_time_window(window=window, settings=settings)
    return await telemetry.get_metric_metadata(
        metric_name=metric_name, start=start_utc, end=end_utc
    )


@router.get("/metrics/series", response_model=MetricSeriesListResponse, summary="Metric series")
async def get_metric_series(
    telemetry: Annotated[TelemetryService, Depends(get_telemetry_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    metric_name: Annotated[str, Query()] = "",
    service_name: Annotated[str | None, Query()] = None,
    service_namespace: Annotated[str | None, Query()] = None,
    window: Annotated[str, Query()] = "15m",
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
) -> MetricSeriesListResponse:
    start_utc, end_utc, _ = resolve_time_window(
        window=window, start=start, end=end, settings=settings
    )
    return await telemetry.get_metric_series(
        metric_name=metric_name,
        service_name=service_name,
        service_namespace=service_namespace,
        start=start_utc,
        end=end_utc,
    )


@router.get("/metrics/labels", response_model=MetricLabelsResponse, summary="Metric labels")
async def get_metric_labels(
    telemetry: Annotated[TelemetryService, Depends(get_telemetry_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    label_name: Annotated[str | None, Query()] = None,
    metric_name: Annotated[str | None, Query()] = None,
    window: Annotated[str, Query()] = "15m",
) -> MetricLabelsResponse:
    start_utc, end_utc, _ = resolve_time_window(window=window, settings=settings)
    return await telemetry.get_metric_labels(
        label_name=label_name, metric_name=metric_name, start=start_utc, end=end_utc
    )


@router.get("/collector", response_model=CollectorStatsResponse, summary="Collector statistics")
async def get_collector_stats(
    telemetry: Annotated[TelemetryService, Depends(get_telemetry_service)],
) -> CollectorStatsResponse:
    return await telemetry.get_collector_stats()


@router.get("/sources", response_model=TelemetrySourcesResponse, summary="Telemetry source status")
async def get_sources_status(
    telemetry: Annotated[TelemetryService, Depends(get_telemetry_service)],
) -> TelemetrySourcesResponse:
    return await telemetry.get_sources_status()
