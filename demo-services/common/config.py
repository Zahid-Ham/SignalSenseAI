"""Shared environment-based configuration for SignalSense AI demo microservices."""

import os
from typing import Literal

from pydantic import BaseModel, Field, field_validator


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class DemoServiceSettings(BaseModel):
    """Validated runtime settings for an instrumented demo microservice."""

    service_name: str = Field(min_length=1, max_length=64)
    service_namespace: str = Field(default="signalsense-demo", min_length=1, max_length=64)
    service_version: str = Field(default="0.1.0", min_length=1, max_length=32)
    deployment_environment: str = Field(default="local-demo", min_length=1, max_length=64)

    host: str = Field(default="0.0.0.0", min_length=1)
    port: int = Field(ge=1, le=65535)

    otel_enabled: bool = True
    otel_exporter_otlp_endpoint: str = Field(default="127.0.0.1:4317", min_length=1)
    otel_exporter_otlp_insecure: bool = True

    user_service_url: str = "http://127.0.0.1:8004"
    order_service_url: str = "http://127.0.0.1:8002"
    payment_service_url: str = "http://127.0.0.1:8003"
    http_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # Local-only fault and noise controls
    fault_controls_enabled: bool = True
    max_artificial_latency_ms: int = Field(default=5000, ge=0, le=10000)
    max_request_bytes: int = Field(default=65536, ge=1024, le=1048576)

    noise_high_cardinality_enabled: bool = False
    noise_high_cardinality_max_keys: int = Field(default=100, ge=1, le=1000)
    noise_repetitive_logs_enabled: bool = False
    noise_repetitive_logs_count: int = Field(default=5, ge=1, le=20)

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("user_service_url", "order_service_url", "payment_service_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @classmethod
    def from_env(cls, default_service_name: str, default_port: int) -> "DemoServiceSettings":
        """Load validated settings from environment variables."""
        return cls(
            service_name=os.getenv("DEMO_SERVICE_NAME", default_service_name),
            service_namespace=os.getenv("DEMO_SERVICE_NAMESPACE", "signalsense-demo"),
            service_version=os.getenv("DEMO_SERVICE_VERSION", "0.1.0"),
            deployment_environment=os.getenv("DEMO_DEPLOYMENT_ENV", "local-demo"),
            host=os.getenv("DEMO_HOST", "0.0.0.0"),
            port=int(os.getenv("DEMO_PORT", str(default_port))),
            otel_enabled=_env_bool("OTEL_ENABLED", True),
            otel_exporter_otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "127.0.0.1:4317"),
            otel_exporter_otlp_insecure=_env_bool("OTEL_EXPORTER_OTLP_INSECURE", True),
            user_service_url=os.getenv("USER_SERVICE_URL", "http://127.0.0.1:8004"),
            order_service_url=os.getenv("ORDER_SERVICE_URL", "http://127.0.0.1:8002"),
            payment_service_url=os.getenv("PAYMENT_SERVICE_URL", "http://127.0.0.1:8003"),
            http_timeout_seconds=float(os.getenv("DEMO_HTTP_TIMEOUT_SECONDS", "5.0")),
            log_level=os.getenv("DEMO_LOG_LEVEL", "INFO"),
            fault_controls_enabled=_env_bool("DEMO_FAULT_CONTROLS_ENABLED", True),
            max_artificial_latency_ms=int(os.getenv("DEMO_MAX_ARTIFICIAL_LATENCY_MS", "5000")),
            max_request_bytes=int(os.getenv("DEMO_MAX_REQUEST_BYTES", "65536")),
            noise_high_cardinality_enabled=_env_bool("DEMO_NOISE_HIGH_CARDINALITY_ENABLED", False),
            noise_high_cardinality_max_keys=int(
                os.getenv("DEMO_NOISE_HIGH_CARDINALITY_MAX_KEYS", "100")
            ),
            noise_repetitive_logs_enabled=_env_bool("DEMO_NOISE_REPETITIVE_LOGS_ENABLED", False),
            noise_repetitive_logs_count=int(os.getenv("DEMO_NOISE_REPETITIVE_LOGS_COUNT", "5")),
        )
