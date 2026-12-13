"""Validated configuration and heuristics for incident & anomaly detection."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator


class IncidentDetectionThresholds(BaseModel):
    """Configurable, validated thresholds for service-health & incident detection."""

    algorithm_version: str = Field(default="1.0.0", min_length=1, max_length=32)
    observation_window_seconds: int = Field(default=120, ge=30, le=3600)
    evaluation_interval_seconds: int = Field(default=30, ge=5, le=3600)
    baseline_lookback_minutes: int = Field(default=60, ge=5, le=1440)
    min_baseline_observations: int = Field(default=4, ge=2, le=100)
    min_request_count: int = Field(default=5, ge=1, le=1000)
    min_histogram_observations: int = Field(default=5, ge=1, le=1000)

    warning_error_rate: float = Field(default=0.05, gt=0.0, le=1.0)
    critical_error_rate: float = Field(default=0.15, gt=0.0, le=1.0)
    recovery_error_rate: float = Field(default=0.02, ge=0.0, le=1.0)

    warning_p95_latency_ms: float = Field(default=500.0, gt=1.0, le=60000.0)
    critical_p95_latency_ms: float = Field(default=1000.0, gt=1.0, le=120000.0)
    recovery_p95_latency_ms: float = Field(default=350.0, gt=1.0, le=60000.0)

    relative_latency_increase_ratio: float = Field(default=2.0, gt=1.0, le=50.0)
    request_rate_zscore_threshold: float = Field(default=3.5, gt=0.5, le=20.0)
    request_rate_relative_spike_ratio: float = Field(default=2.5, gt=1.0, le=50.0)

    min_consecutive_abnormal_for_incident: int = Field(default=2, ge=1, le=20)
    min_consecutive_healthy_for_recovery: int = Field(default=2, ge=1, le=20)
    recovery_hold_seconds: int = Field(default=30, ge=0, le=3600)
    correlation_window_seconds: int = Field(default=180, ge=10, le=3600)
    cooldown_seconds: int = Field(default=120, ge=0, le=3600)
    max_telemetry_age_seconds: int = Field(default=300, ge=30, le=3600)
    max_monitored_services: int = Field(default=25, ge=1, le=200)
    max_concurrent_evaluations: int = Field(default=1, ge=1, le=8)

    mad_floor_error_rate: float = Field(default=0.01, gt=0.0, le=0.5)
    mad_floor_latency_ms: float = Field(default=25.0, gt=0.1, le=1000.0)
    mad_floor_rps: float = Field(default=0.2, gt=0.01, le=100.0)

    @model_validator(mode="after")
    def _validate_ordering(self) -> IncidentDetectionThresholds:
        if self.recovery_error_rate >= self.warning_error_rate:
            raise ValueError("recovery_error_rate must be < warning_error_rate.")
        if self.warning_error_rate >= self.critical_error_rate:
            raise ValueError("warning_error_rate must be < critical_error_rate.")
        if self.recovery_p95_latency_ms >= self.warning_p95_latency_ms:
            raise ValueError("recovery_p95_latency_ms must be < warning_p95_latency_ms.")
        if self.warning_p95_latency_ms >= self.critical_p95_latency_ms:
            raise ValueError("warning_p95_latency_ms must be < critical_p95_latency_ms.")
        return self

    def config_fingerprint(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_incident_thresholds(path: Path | None = None) -> IncidentDetectionThresholds:
    """Load incident_detection section from YAML if present, else use defaults."""
    if path is None or not path.exists():
        return IncidentDetectionThresholds()
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return IncidentDetectionThresholds()
    section = raw.get("incident_detection", raw)
    if not isinstance(section, dict):
        return IncidentDetectionThresholds()
    return IncidentDetectionThresholds.model_validate(section)
