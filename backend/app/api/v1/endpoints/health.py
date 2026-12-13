"""Foundational root, health, readiness, dependency, and version endpoints."""

import asyncio
from datetime import UTC, datetime
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import Engine

from app.api.dependencies import (
    get_app_settings,
    get_collector_client,
    get_db_engine,
    get_grafana_client,
    get_loki_client,
    get_prometheus_client,
    get_tempo_client,
)
from app.core.config import Settings
from app.db.session import check_database_connectivity
from app.integrations.base_client import BaseIntegrationClient
from app.integrations.collector_client import CollectorClient
from app.integrations.grafana_client import GrafanaClient
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient
from app.integrations.tempo_client import TempoClient
from app.schemas.common import (
    DependenciesResponse,
    DependencyStatusItem,
    HealthResponse,
    ReadinessResponse,
    RootInfoResponse,
    VersionResponse,
    utc_now,
)

root_router = APIRouter(tags=["System"])
router = APIRouter(tags=["Health & System"])


async def _check_integration(client: BaseIntegrationClient) -> DependencyStatusItem:
    checked_at = datetime.now(UTC)
    if not client.is_configured:
        return DependencyStatusItem(
            status="not_configured",
            detail="Endpoint URL is not configured.",
            checked_at=checked_at,
        )
    ok, dur, err = await client.check_health()  # type: ignore[attr-defined]
    return DependencyStatusItem(
        status="healthy" if ok else "unavailable",
        detail=err,
        duration_ms=dur,
        checked_at=checked_at,
    )


@root_router.get(
    "/",
    response_model=RootInfoResponse,
    summary="Root API information",
    description="Returns basic backend metadata and OpenAPI documentation paths.",
)
def get_root_info(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> RootInfoResponse:
    """Return basic backend identification and documentation links."""
    return RootInfoResponse(
        name=settings.app_name,
        version=settings.app_version,
        api_prefix=settings.api_v1_prefix,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )


@root_router.get(
    "/health",
    response_model=HealthResponse,
    summary="Root liveness probe (context.md compatibility alias)",
)
def get_root_health(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> HealthResponse:
    return get_health(settings=settings)


@root_router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Root readiness probe (context.md compatibility alias)",
)
def get_root_readiness(
    engine: Annotated[Engine, Depends(get_db_engine)],
) -> ReadinessResponse | JSONResponse:
    return get_readiness(engine=engine)


@root_router.get(
    "/metrics",
    include_in_schema=False,
    summary="Prometheus intelligence & API metrics endpoint",
)
def get_prometheus_metrics(request: Request) -> Response:
    exporter = getattr(request.app.state, "metrics_exporter", None)
    if exporter is None:
        return Response(content=b"", media_type="text/plain", status_code=503)
    payload, content_type = exporter.render()
    return Response(content=payload, media_type=content_type)


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Liveness probe",
    description="Verifies that the FastAPI process is running and serving requests.",
)
def get_health(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> HealthResponse:
    """Report application liveness without depending on external backends."""
    return HealthResponse(
        status="healthy",
        service=settings.api_title,
        version=settings.app_version,
        timestamp=utc_now(),
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ReadinessResponse,
            "description": "Application database is unavailable.",
        }
    },
    summary="Readiness probe",
    description="Verifies foundational readiness including a live SQLite connectivity check.",
)
def get_readiness(
    engine: Annotated[Engine, Depends(get_db_engine)],
) -> ReadinessResponse | JSONResponse:
    """Verify database connectivity and return 200 when ready or 503 when unavailable."""
    db_ok, db_error = check_database_connectivity(engine)
    db_check = (
        DependencyStatusItem(status="healthy")
        if db_ok
        else DependencyStatusItem(status="unavailable", detail=db_error)
    )
    payload = ReadinessResponse(
        status="ready" if db_ok else "not_ready",
        checks={
            "application": DependencyStatusItem(status="healthy"),
            "database": db_check,
        },
        timestamp=utc_now(),
    )
    if not db_ok:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(mode="json"),
        )
    return payload


@router.get(
    "/health/dependencies",
    response_model=DependenciesResponse,
    summary="Dependency status",
    description="Runs live bounded connectivity checks for SQLite and observability integrations.",
)
async def get_dependencies_status(
    engine: Annotated[Engine, Depends(get_db_engine)],
    prometheus: Annotated[PrometheusClient, Depends(get_prometheus_client)],
    loki: Annotated[LokiClient, Depends(get_loki_client)],
    tempo: Annotated[TempoClient, Depends(get_tempo_client)],
    grafana: Annotated[GrafanaClient, Depends(get_grafana_client)],
    collector: Annotated[CollectorClient, Depends(get_collector_client)],
) -> DependenciesResponse:
    """Return live connectivity status of foundational and observability dependencies."""
    db_res, prom_item, loki_item, tempo_item, graf_item, col_item = await asyncio.gather(
        anyio.to_thread.run_sync(check_database_connectivity, engine),
        _check_integration(prometheus),
        _check_integration(loki),
        _check_integration(tempo),
        _check_integration(grafana),
        _check_integration(collector),
    )
    db_ok, db_error = db_res
    db_status = (
        DependencyStatusItem(status="healthy", checked_at=utc_now())
        if db_ok
        else DependencyStatusItem(status="unavailable", detail=db_error, checked_at=utc_now())
    )
    return DependenciesResponse(
        status="ready" if db_ok else "not_ready",
        dependencies={
            "database": db_status,
            "prometheus": prom_item,
            "loki": loki_item,
            "tempo": tempo_item,
            "grafana": graf_item,
            "otel_collector": col_item,
        },
        timestamp=utc_now(),
    )


@router.get(
    "/version",
    response_model=VersionResponse,
    summary="Application version",
    description="Returns non-sensitive application and API version metadata.",
)
def get_version(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> VersionResponse:
    """Return configured application and API version metadata."""
    return VersionResponse(
        name=settings.app_name,
        version=settings.app_version,
        api_version="v1",
    )
