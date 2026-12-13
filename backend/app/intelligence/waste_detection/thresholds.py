"""Validated configuration and threshold heuristics for telemetry waste detection."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

DEFAULT_PROTECTED_METRIC_LABELS: list[str] = [
    "__name__",
    "service_name",
    "service_namespace",
    "deployment_environment",
    "job",
    "instance",
    "exported_job",
    "exported_instance",
    "le",
    "method",
    "http_method",
    "http_request_method",
    "route",
    "http_route",
    "status_code",
    "http_status_code",
    "http_response_status_code",
    "outcome",
    "error_type",
    "telemetry_sdk_name",
]

DEFAULT_HIGH_CARDINALITY_LABEL_HINTS: list[str] = [
    "request_id",
    "session_id",
    "synthetic_session_id",
    "user_id",
    "transaction_id",
    "order_id",
    "trace_id",
    "span_id",
    "correlation_id",
    "path",
    "raw_path",
    "url",
    "http_target",
]

DEFAULT_PROTECTED_LOG_SEVERITIES: list[str] = [
    "WARN",
    "WARNING",
    "ERROR",
    "FATAL",
    "CRITICAL",
    "UNKNOWN",
]

DEFAULT_PROTECTED_LOG_KEYWORDS: list[str] = [
    "error",
    "exception",
    "traceback",
    "auth",
    "unauthorized",
    "forbidden",
    "security",
    "audit",
    "payment_declined",
    "declined",
    "failed",
    "failure",
    "timeout",
    "incident",
]


class WasteDetectionThresholds(BaseModel):
    """Configurable, conservative heuristics for multi-signal waste detection."""

    algorithm_version: str = Field(default="1.0.0", min_length=1, max_length=32)
    default_analysis_window: str = Field(default="15m")
    max_analysis_window_hours: int = Field(default=24, ge=1, le=168)
    max_services_per_analysis: int = Field(default=25, ge=1, le=200)
    max_metrics_per_analysis: int = Field(default=50, ge=1, le=500)
    max_metric_series_inspected: int = Field(default=2000, ge=10, le=5000)
    max_labels_per_metric: int = Field(default=30, ge=1, le=200)
    max_log_records_retrieved: int = Field(default=500, ge=10, le=2000)
    max_trace_search_results: int = Field(default=50, ge=1, le=500)
    max_full_traces_retrieved: int = Field(default=25, ge=1, le=200)
    max_spans_inspected: int = Field(default=2000, ge=10, le=20000)
    max_analysis_concurrency: int = Field(default=2, ge=1, le=16)
    analysis_timeout_seconds: float = Field(default=25.0, gt=1.0, le=120.0)

    # Metric cardinality heuristics
    metric_min_series_for_cardinality: int = Field(default=5, ge=1, le=1000)
    metric_high_series_threshold: int = Field(default=25, ge=2, le=10000)
    metric_excessive_series_threshold: int = Field(default=100, ge=5, le=50000)
    label_distinct_values_threshold: int = Field(default=10, ge=2, le=10000)
    label_uniqueness_ratio_threshold: float = Field(default=0.5, gt=0.0, le=1.0)
    label_min_coverage_ratio: float = Field(default=0.5, gt=0.0, le=1.0)
    metric_growth_ratio_threshold: float = Field(default=2.0, gt=1.0, le=100.0)
    metric_min_growth_delta: int = Field(default=10, ge=1, le=10000)
    protected_metric_labels: list[str] = Field(
        default_factory=lambda: list(DEFAULT_PROTECTED_METRIC_LABELS)
    )
    high_cardinality_label_hints: list[str] = Field(
        default_factory=lambda: list(DEFAULT_HIGH_CARDINALITY_LABEL_HINTS)
    )

    # Log repetition heuristics
    log_min_sample_size: int = Field(default=5, ge=1, le=1000)
    log_min_group_occurrences: int = Field(default=3, ge=2, le=1000)
    log_repetition_share_threshold: float = Field(default=0.15, gt=0.0, le=1.0)
    log_high_repetition_count: int = Field(default=10, ge=2, le=10000)
    protected_log_severities: list[str] = Field(
        default_factory=lambda: list(DEFAULT_PROTECTED_LOG_SEVERITIES)
    )
    protected_log_keywords: list[str] = Field(
        default_factory=lambda: list(DEFAULT_PROTECTED_LOG_KEYWORDS)
    )

    # Trace similarity & slow protection heuristics
    trace_min_sample_size: int = Field(default=4, ge=1, le=500)
    trace_min_healthy_group_size: int = Field(default=3, ge=2, le=500)
    trace_slow_threshold_ms: float = Field(default=500.0, gt=1.0, le=60000.0)
    trace_operation_slow_thresholds_ms: dict[str, float] = Field(
        default_factory=lambda: {
            "POST /api/v1/checkout": 500.0,
            "GET /api/v1/users/{user_id}": 250.0,
        }
    )

    def config_fingerprint(self) -> str:
        """Return a deterministic SHA-256 fingerprint of the threshold configuration."""
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_waste_thresholds(path: Path | None = None) -> WasteDetectionThresholds:
    """Load and validate thresholds from an optional YAML file or use defaults."""
    if path is None or not path.exists():
        return WasteDetectionThresholds()
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return WasteDetectionThresholds()
    return WasteDetectionThresholds.model_validate(raw)
