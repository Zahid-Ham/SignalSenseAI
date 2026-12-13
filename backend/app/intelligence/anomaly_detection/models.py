"""Typed domain models for service health, baselines, anomalies, incidents, and governor."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ServiceHealthState = Literal[
    "unknown", "initialising", "healthy", "degraded", "incident", "recovering"
]
IncidentLifecycleState = Literal["pending", "active", "recovering", "resolved"]
IncidentSeverity = Literal["informational", "warning", "critical"]
BaselineState = Literal["initialising", "insufficient_data", "ready", "stale"]


class ServiceHealthObservation(BaseModel):
    """Point-in-window service health telemetry snapshot (never turns missing into 0)."""

    service_id: str
    service_name: str
    service_namespace: str
    window_start: datetime
    window_end: datetime
    observed_at: datetime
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
    completeness: Literal["complete", "partial", "insufficient", "unavailable"] = "complete"
    source_backend: str = "prometheus"
    confidence: Literal["low", "medium", "high"] = "medium"
    collector_degraded: bool = False
    warnings: list[str] = Field(default_factory=list)


class BaselineStats(BaseModel):
    """Robust rolling historical baseline for a single metric on a service."""

    service_id: str
    metric_name: str
    state: BaselineState
    sample_count: int = 0
    median: float | None = None
    mad: float | None = None
    mean: float | None = None
    std: float | None = None
    p95: float | None = None
    expected_low: float | None = None
    expected_high: float | None = None
    frozen_during_incident: bool = False


class AnomalyEvidence(BaseModel):
    """Explainable statistical or threshold anomaly observation."""

    service_id: str
    metric_name: str
    current_value: float | None = None
    baseline_value: float | None = None
    expected_range: tuple[float, float] | None = None
    absolute_deviation: float | None = None
    relative_deviation: float | None = None
    statistical_score: float | None = None
    threshold_exceeded: str
    window_start: datetime
    window_end: datetime
    sample_count: float | None = None
    severity: IncidentSeverity
    confidence: Literal["low", "medium", "high"]
    detection_method: Literal["absolute_threshold", "rolling_baseline", "combined", "availability"]
    is_technical_incident_signal: bool = True
    explanation: str
    warnings: list[str] = Field(default_factory=list)


class GovernorHealthContract(BaseModel):
    """Typed read-only health decision input for future Command 14 Budget Governor."""

    global_health_state: ServiceHealthState
    service_health_states: dict[str, ServiceHealthState] = Field(default_factory=dict)
    active_incident_count: int = 0
    critical_incident_count: int = 0
    affected_services: list[str] = Field(default_factory=list)
    highest_severity: IncidentSeverity | None = None
    confidence: Literal["low", "medium", "high"] = "medium"
    telemetry_freshness_seconds: float | None = None
    recovery_in_progress: bool = False
    last_state_transition: datetime | None = None
    fail_safe_note: str = (
        "Unknown or stale health must be treated conservatively; never assume healthy."
    )
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
