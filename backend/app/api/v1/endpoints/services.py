"""Service inventory API endpoints."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_app_settings, get_inventory_service
from app.core.config import Settings
from app.schemas.service import ServiceDetailResponse, ServiceInventoryResponse
from app.services.inventory_service import InventoryService
from app.services.telemetry_service import resolve_time_window

router = APIRouter(prefix="/services", tags=["Services"])


@router.get(
    "",
    response_model=ServiceInventoryResponse,
    summary="Service inventory",
    description="Discovers monitored services from Prometheus, Loki, and Tempo telemetry.",
)
async def list_services(
    inventory: Annotated[InventoryService, Depends(get_inventory_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    namespace: Annotated[str | None, Query(description="Namespace filter or '*' for all.")] = None,
    window: Annotated[str, Query()] = "15m",
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
    use_cache: Annotated[bool, Query()] = True,
) -> ServiceInventoryResponse:
    start_utc, end_utc, _ = resolve_time_window(
        window=window, start=start, end=end, settings=settings
    )
    return await inventory.list_services(
        namespace=namespace, start=start_utc, end=end_utc, use_cache=use_cache
    )


@router.get(
    "/{service_id:path}",
    response_model=ServiceDetailResponse,
    summary="Service detail",
    description="Returns telemetry availability and metrics for a specific service.",
)
async def get_service_detail(
    service_id: str,
    inventory: Annotated[InventoryService, Depends(get_inventory_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    window: Annotated[str, Query()] = "15m",
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
) -> ServiceDetailResponse:
    start_utc, end_utc, _ = resolve_time_window(
        window=window, start=start, end=end, settings=settings
    )
    return await inventory.get_service_detail(service_id=service_id, start=start_utc, end=end_utc)
