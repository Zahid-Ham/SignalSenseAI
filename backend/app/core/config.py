"""Centralised application configuration using Pydantic Settings."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent


def _resolve_repo_path(path_value: Path) -> Path:
    """Resolve a relative path against the repository root."""
    if path_value.is_absolute():
        return path_value
    return (REPO_ROOT / path_value).resolve()


def _resolve_sqlite_url(raw_url: str) -> tuple[str, Path | None]:
    """Normalise SQLite URLs so relative paths always anchor at the repository root."""
    if raw_url in {"sqlite://", "sqlite:///:memory:"}:
        return raw_url, None

    prefix = "sqlite:///"
    if not raw_url.startswith(prefix):
        raise ValueError("Only SQLite URLs starting with 'sqlite:///' are supported in MVP.")

    remainder = raw_url[len(prefix) :]
    if not remainder:
        raise ValueError("SQLite database URL must specify a path or ':memory:'.")

    if remainder == ":memory:" or remainder.startswith("file::memory:"):
        return raw_url, None

    # Windows absolute path (e.g. C:/...) or POSIX absolute path (starts with '/')
    is_windows_abs = len(remainder) >= 2 and remainder[1] == ":" and remainder[0].isalpha()
    if remainder.startswith("/") or is_windows_abs:
        db_path = Path(remainder).resolve()
    else:
        db_path = (REPO_ROOT / remainder).resolve()

    return f"sqlite:///{db_path.as_posix()}", db_path


class Settings(BaseSettings):
    """Typed and validated application settings for SignalSense AI."""

    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = Field(default="SignalSense AI", min_length=1, max_length=100)
    api_title: str = Field(default="SignalSense AI API", min_length=1, max_length=120)
    app_version: str = Field(default="0.1.0", min_length=1, max_length=32)
    app_env: Literal["development", "testing", "staging", "production"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    app_host: str = Field(default="127.0.0.1", min_length=1)
    app_port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["text", "json"] = "text"

    # Database
    database_url: str = Field(default="sqlite:///data/database/signalsense.db", min_length=1)
    database_timeout_seconds: float = Field(default=5.0, gt=0.0, le=120.0)

    # CORS
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    cors_allow_methods: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    )
    cors_allow_headers: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["Content-Type", "Authorization", "X-Request-ID"]
    )
    cors_allow_credentials: bool = False

    # Observability infrastructure (host-based local defaults)
    prometheus_url: str = "http://127.0.0.1:9090"
    loki_url: str = "http://127.0.0.1:3100"
    tempo_url: str = "http://127.0.0.1:3200"
    grafana_url: str = "http://127.0.0.1:3000"
    grafana_public_url: str = "http://127.0.0.1:3000"
    grafana_username: str = ""
    grafana_password: str = ""
    otel_collector_health_url: str = "http://127.0.0.1:13133"
    otel_exporter_otlp_endpoint: str = "http://127.0.0.1:4317"
    otel_exporter_otlp_http_endpoint: str = "http://127.0.0.1:4318"

    # Integration client HTTP, retry, query-safety, and cache settings
    http_timeout_seconds: float = Field(default=10.0, gt=0.0, le=300.0)
    integration_connect_timeout_seconds: float = Field(default=3.0, gt=0.1, le=60.0)
    integration_read_timeout_seconds: float = Field(default=10.0, gt=0.1, le=120.0)
    integration_max_connections: int = Field(default=20, ge=1, le=200)
    integration_max_keepalive_connections: int = Field(default=10, ge=0, le=100)
    integration_max_retries: int = Field(default=2, ge=0, le=5)
    integration_retry_backoff_seconds: float = Field(default=0.25, ge=0.0, le=10.0)
    integration_max_response_bytes: int = Field(default=5_242_880, ge=65_536, le=52_428_800)

    max_query_range_hours: int = Field(default=24, ge=1, le=168)
    max_log_entries: int = Field(default=200, ge=1, le=2000)
    max_trace_results: int = Field(default=50, ge=1, le=500)
    max_metric_series: int = Field(default=500, ge=1, le=5000)
    default_query_step_seconds: int = Field(default=15, ge=1, le=3600)

    cache_ttl_seconds: float = Field(default=15.0, ge=0.0, le=300.0)
    cache_max_entries: int = Field(default=256, ge=16, le=4096)
    default_service_namespace: str = Field(default="signalsense-demo", min_length=1, max_length=64)

    # Background analysis intervals (inactive until Phase 6/7)
    telemetry_analysis_interval_seconds: int = Field(default=60, ge=5, le=86400)
    incident_analysis_interval_seconds: int = Field(default=30, ge=5, le=86400)

    # On-demand waste detection engine limits (Command 9)
    waste_thresholds_file: Path | None = None
    analysis_timeout_seconds: float = Field(default=25.0, gt=1.0, le=120.0)
    analysis_max_concurrency: int = Field(default=2, ge=1, le=16)

    # Incident detection & scheduler settings (Command 11)
    incident_scheduler_enabled: bool = False
    incident_evaluation_timeout_seconds: float = Field(default=20.0, gt=1.0, le=120.0)

    # Budget governor scheduler settings (Command 14 — disabled by default)
    governor_scheduler_enabled: bool = False

    # Policy directories
    policy_config_dir: Path = Path("configs/policies")
    otel_collector_generated_dir: Path = Path("infrastructure/otel-collector/generated")

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("api_v1_prefix")
    @classmethod
    def _validate_api_prefix(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith("/") or len(cleaned) < 2 or cleaned.endswith("/"):
            raise ValueError("api_v1_prefix must start with '/' and not end with '/'.")
        return cleaned

    @field_validator("cors_origins", "cors_allow_methods", "cors_allow_headers", mode="before")
    @classmethod
    def _parse_str_list(cls, value: object) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("Expected a JSON list of strings.")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        raise ValueError("Must be a list of strings or comma-separated string.")

    @field_validator("cors_origins")
    @classmethod
    def _validate_cors_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            if origin == "*":
                continue
            parsed = urlparse(origin)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError(f"Invalid CORS origin: {origin!r}")
        return origins

    @field_validator(
        "prometheus_url",
        "loki_url",
        "tempo_url",
        "grafana_url",
        "grafana_public_url",
        "otel_collector_health_url",
        "otel_exporter_otlp_endpoint",
        "otel_exporter_otlp_http_endpoint",
    )
    @classmethod
    def _validate_http_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned:
            return ""
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Invalid URL configuration: {value!r}")
        return cleaned

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: str) -> str:
        cleaned = value.strip()
        _resolve_sqlite_url(cleaned)
        return cleaned

    @model_validator(mode="after")
    def _validate_cors_security(self) -> "Settings":
        if self.cors_allow_credentials and "*" in self.cors_origins:
            raise ValueError(
                "Wildcard CORS origin '*' cannot be combined with cors_allow_credentials=True."
            )
        return self

    @property
    def resolved_database_url(self) -> str:
        """Return the SQLite URL with relative paths anchored to the repository root."""
        url, _ = _resolve_sqlite_url(self.database_url)
        return url

    @property
    def sqlite_database_path(self) -> Path | None:
        """Return the resolved filesystem path for file-backed SQLite, or None for in-memory."""
        _, db_path = _resolve_sqlite_url(self.database_url)
        return db_path

    @property
    def resolved_policy_config_dir(self) -> Path:
        """Return the policy configuration directory anchored to the repository root."""
        return _resolve_repo_path(self.policy_config_dir)

    @property
    def resolved_otel_collector_generated_dir(self) -> Path:
        """Return the generated Collector config directory anchored to the repository root."""
        return _resolve_repo_path(self.otel_collector_generated_dir)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance for runtime use."""
    return Settings()
