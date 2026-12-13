"""Unified Pydantic schemas for metrics, logs, traces, collector stats, and overview."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class QueryWindowMetadata(BaseModel):
    """Consistent UTC time window and freshness metadata for telemetry responses."""

    start: datetime
    end: datetime
    queried_at: datetime
    step_seconds: int | None = None
    source_backend: str
    result_count: int = 0
    limit: int | None = None
    truncated: bool = False
    cached: bool = False
    stale: bool = False
    warnings: list[str] = Field(default_factory=list)


class MetricSampleSchema(BaseModel):
    timestamp: datetime | None = None
    value: float | None = None


class MetricSeriesSchema(BaseModel):
    metric: dict[str, str] = Field(default_factory=dict)
    samples: list[MetricSampleSchema] = Field(default_factory=list)


class MetricsQueryResponse(BaseModel):
    metadata: QueryWindowMetadata
    result_type: str
    series: list[MetricSeriesSchema] = Field(default_factory=list)


class MetricMetadataResponse(BaseModel):
    metadata: QueryWindowMetadata
    metrics: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


class MetricSeriesListResponse(BaseModel):
    metadata: QueryWindowMetadata
    series: list[dict[str, str]] = Field(default_factory=list)


class MetricLabelsResponse(BaseModel):
    metadata: QueryWindowMetadata
    labels: list[str] = Field(default_factory=list)
    label_values: list[str] | None = None


class LogRecordSchema(BaseModel):
    timestamp: datetime | None = None
    timestamp_ns: str
    service_name: str | None = None
    service_namespace: str | None = None
    severity: str | None = None
    message: str
    trace_id: str | None = None
    span_id: str | None = None
    correlation_id: str | None = None
    operation: str | None = None
    outcome: str | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    source_backend: str = "loki"


class LogsQueryResponse(BaseModel):
    metadata: QueryWindowMetadata
    stream_count: int = 0
    retrieved_payload_bytes: int = 0
    records: list[LogRecordSchema] = Field(default_factory=list)


class LogSummaryResponse(BaseModel):
    metadata: QueryWindowMetadata
    total_logs: float | None = None
    by_service: dict[str, float] = Field(default_factory=dict)
    by_severity: dict[str, float] = Field(default_factory=dict)
    repetitive_noise_logs: float | None = None


class TraceSummarySchema(BaseModel):
    trace_id: str
    root_service: str | None = None
    root_operation: str | None = None
    start_time: datetime | None = None
    duration_ms: float | None = None
    span_count: int | None = None


class TracesSearchResponse(BaseModel):
    metadata: QueryWindowMetadata
    traces: list[TraceSummarySchema] = Field(default_factory=list)


class SpanDetailSchema(BaseModel):
    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    service_name: str
    name: str
    kind: str
    start_time: datetime | None = None
    end_time: datetime | None = None
    duration_ms: float | None = None
    status_code: str
    status_message: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    events: list[dict[str, Any]] = Field(default_factory=list)


class TraceDetailResponse(BaseModel):
    trace_id: str
    services: list[str] = Field(default_factory=list)
    span_count: int = 0
    has_error: bool = False
    spans: list[SpanDetailSchema] = Field(default_factory=list)
    grafana_explore_url: str | None = None
    query_duration_ms: float = 0.0


class CollectorStatsResponse(BaseModel):
    healthy: bool
    health_check_duration_ms: float
    health_detail: str | None = None
    scrape_targets: list[dict[str, Any]] = Field(default_factory=list)
    metrics: dict[str, float | None] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    queried_at: datetime


class TelemetrySourceStatus(BaseModel):
    name: str
    status: Literal["healthy", "unavailable", "not_configured"]
    duration_ms: float | None = None
    detail: str | None = None
    checked_at: datetime


class TelemetrySourcesResponse(BaseModel):
    overall_status: Literal["healthy", "degraded", "unavailable"]
    sources: list[TelemetrySourceStatus]
    checked_at: datetime


class OverviewResponse(BaseModel):
    metadata: QueryWindowMetadata
    partial_data: bool = False
    service_count: int | None = None
    services_with_metrics: int | None = None
    services_with_logs: int | None = None
    services_with_traces: int | None = None
    gateway_request_rate: float | None = None
    gateway_technical_error_rate: float | None = None
    gateway_p95_latency_ms: float | None = None
    aggregate_service_request_rate: float | None = None
    active_metric_series_count: int | None = None
    log_count_window: float | None = None
    collector: CollectorStatsResponse | None = None
    sources: list[TelemetrySourceStatus] = Field(default_factory=list)
    cost_summary: dict[str, Any] | None = None
    incident_summary: dict[str, Any] | None = None
    recommendation_summary: dict[str, Any] | None = None
    policy_summary: dict[str, Any] | None = None
    governor_summary: dict[str, Any] | None = None
    evaluation_summary: dict[str, Any] | None = None
