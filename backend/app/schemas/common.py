"""Shared Pydantic schemas for foundational API and error responses."""

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(UTC)


class ErrorDetail(BaseModel):
    """Machine-readable error payload included in API error responses."""

    code: str
    message: str
    request_id: str | None = None
    details: Any = None


class ErrorResponse(BaseModel):
    """Standard top-level error envelope."""

    error: ErrorDetail


class RootInfoResponse(BaseModel):
    """Basic non-sensitive backend metadata returned at the root path."""

    name: str
    version: str
    api_prefix: str
    docs_url: str
    redoc_url: str
    openapi_url: str


class HealthResponse(BaseModel):
    """Liveness probe response."""

    status: Literal["healthy"] = "healthy"
    service: str
    version: str
    timestamp: datetime = Field(default_factory=utc_now)


class DependencyStatusItem(BaseModel):
    """Individual dependency health or check state."""

    status: Literal["healthy", "unavailable", "not_checked", "not_configured"]
    detail: str | None = None
    duration_ms: float | None = None
    checked_at: datetime | None = None


class ReadinessResponse(BaseModel):
    """Readiness probe response reflecting foundational resource availability."""

    status: Literal["ready", "not_ready"]
    checks: dict[str, DependencyStatusItem]
    timestamp: datetime = Field(default_factory=utc_now)


class DependenciesResponse(BaseModel):
    """Visibility into foundational and future observability dependencies."""

    status: Literal["ready", "not_ready"]
    dependencies: dict[str, DependencyStatusItem]
    timestamp: datetime = Field(default_factory=utc_now)


class VersionResponse(BaseModel):
    """Non-sensitive application version metadata."""

    name: str
    version: str
    api_version: str


class GrafanaDashboardInfo(BaseModel):
    """Read-only metadata for a provisioned SignalSense AI Grafana dashboard."""

    uid: str
    title: str
    category: str
    description: str
    file_name: str
    relative_url: str
    available: bool


class GrafanaDashboardListResponse(BaseModel):
    """Discovery payload listing provisioned Grafana dashboards."""

    grafana_base_url: str
    dashboards: list[GrafanaDashboardInfo]
    total: int
