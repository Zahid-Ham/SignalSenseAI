"""Pydantic schemas for unified telemetry-driven service inventory."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.telemetry import QueryWindowMetadata


class ServiceInventoryItem(BaseModel):
    """Discovered monitored service with signal availability and bounded metrics."""

    service_id: str
    service_name: str
    service_namespace: str
    metrics_available: bool = False
    logs_available: bool = False
    traces_available: bool = False
    discovery_sources: list[str] = Field(default_factory=list)
    request_rate: float | None = None
    technical_error_rate: float | None = None
    mean_latency_ms: float | None = None
    p95_latency_ms: float | None = None
    metric_series_count: int | None = None
    log_count_window: float | None = None
    recent_trace_count: int | None = None
    warnings: list[str] = Field(default_factory=list)


class ServiceInventoryResponse(BaseModel):
    metadata: QueryWindowMetadata
    partial_data: bool = False
    services: list[ServiceInventoryItem] = Field(default_factory=list)


class ServiceDetailResponse(BaseModel):
    metadata: QueryWindowMetadata
    partial_data: bool = False
    service: ServiceInventoryItem
    queried_at: datetime
