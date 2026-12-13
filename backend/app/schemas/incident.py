"""Pydantic request and response schemas for incident detection and service health."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.intelligence.anomaly_detection.models import (
    GovernorHealthContract,
    IncidentLifecycleState,
    IncidentSeverity,
    ServiceHealthState,
)


class IncidentEvaluateRequest(BaseModel):
    """Validated manual evaluation trigger payload."""

    window_seconds: int | None = Field(default=None, ge=30, le=3600)
    end: datetime | None = None
    service_namespace: str | None = Field(default=None, min_length=1, max_length=128)
    service_names: list[str] | None = Field(default=None, max_length=25)
    include_supplementary_evidence: bool = True


class IncidentTimelineEventResponse(BaseModel):
    id: str
    incident_id: str
    from_state: str | None = None
    to_state: str
    severity: str
    reason: str
    metrics_snapshot: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime


class IncidentResponse(BaseModel):
    id: str
    fingerprint: str
    service_id: str
    service_name: str
    service_namespace: str
    category: str
    severity: IncidentSeverity | str
    lifecycle_state: IncidentLifecycleState | str
    title: str
    summary: str
    first_observed_at: datetime
    confirmed_at: datetime | None = None
    latest_observed_at: datetime
    recovery_started_at: datetime | None = None
    resolved_at: datetime | None = None
    consecutive_abnormal: int
    consecutive_healthy: int
    affected_services: list[str] = Field(default_factory=list)
    correlation_group_id: str | None = None
    suspected_originating_service: str | None = None
    evidence_summary: dict[str, Any] = Field(default_factory=dict)
    config_fingerprint: str
    algorithm_version: str
    created_at: datetime
    updated_at: datetime


class IncidentListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    incidents: list[IncidentResponse]


class IncidentSummaryResponse(BaseModel):
    active_count: int
    pending_count: int
    recovering_count: int
    critical_count: int
    warning_count: int
    latest_incident_at: datetime | None = None
    latest_evaluation_at: datetime | None = None
    global_health_state: ServiceHealthState | str


class ServiceHealthResponse(BaseModel):
    service_id: str
    service_name: str
    service_namespace: str
    health_state: ServiceHealthState | str
    previous_state: str | None = None
    state_reason: str
    request_count: float | None = None
    request_rate: float | None = None
    technical_failure_count: float | None = None
    technical_error_rate: float | None = None
    business_decline_count: float | None = None
    business_decline_rate: float | None = None
    p50_latency_ms: float | None = None
    p95_latency_ms: float | None = None
    p99_latency_ms: float | None = None
    histogram_observations: float | None = None
    data_freshness_seconds: float | None = None
    completeness: str
    confidence: str
    active_anomaly_count: int
    active_incident_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    observed_at: datetime


class ServiceHealthListResponse(BaseModel):
    total: int
    services: list[ServiceHealthResponse]


class DetectionEvaluationResponse(BaseModel):
    id: str
    started_at: datetime
    completed_at: datetime | None = None
    window_start: datetime
    window_end: datetime
    services_evaluated: int
    successful_observations: int
    missing_observations: int
    baseline_ready_count: int
    anomalies_detected: int
    incidents_created: int
    incidents_updated: int
    incidents_resolved: int
    duration_ms: float | None = None
    config_fingerprint: str
    status: str
    warnings: list[str] = Field(default_factory=list)
    error_message: str | None = None
    created_at: datetime


class DetectionEvaluationListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    evaluations: list[DetectionEvaluationResponse]


__all__ = [
    "DetectionEvaluationListResponse",
    "DetectionEvaluationResponse",
    "GovernorHealthContract",
    "IncidentEvaluateRequest",
    "IncidentListResponse",
    "IncidentResponse",
    "IncidentSummaryResponse",
    "IncidentTimelineEventResponse",
    "ServiceHealthListResponse",
    "ServiceHealthResponse",
]
