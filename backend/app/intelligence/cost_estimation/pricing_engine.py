"""Configurable, unit-safe telemetry pricing profile validation and management."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator

from app.intelligence.cost_estimation.units import (
    require_fraction,
    require_non_negative,
    validate_currency_code,
)


class PricingProfileSpec(BaseModel):
    """Validated provider-independent pricing configuration."""

    profile_name: str = Field(
        default="illustrative-observability-standard", min_length=1, max_length=128
    )
    description: str = Field(
        default=(
            "Illustrative provider-independent observability pricing profile "
            "for local FinOps modelling."
        )
    )
    currency: str = Field(default="USD")
    pricing_model_type: str = Field(default="hybrid_signal_based", min_length=1, max_length=64)
    pricing_version: str = Field(default="1.0.0", min_length=1, max_length=32)
    source_description: str = Field(default="SignalSense AI illustrative demonstration baseline")
    is_illustrative: bool = True
    billing_month_days: int = Field(default=30, ge=28, le=31)

    # Metrics
    metric_billing_model: Literal["active_series", "per_million_samples"] = "active_series"
    metric_price_per_active_series_month: Decimal = Field(default=Decimal("0.1500"))
    metric_price_per_million_samples: Decimal = Field(default=Decimal("0.1000"))
    metric_storage_enabled: bool = True
    metric_price_per_gb_month_storage: Decimal = Field(default=Decimal("0.1000"))
    metric_retention_days: int = Field(default=30, ge=1, le=3650)
    metric_bytes_per_sample_estimate: int = Field(default=2, ge=1, le=1024)
    metric_scrape_interval_seconds: int = Field(default=15, ge=1, le=3600)

    # Logs
    log_billing_model: Literal["per_gb_ingested", "per_million_records"] = "per_gb_ingested"
    log_price_per_gb_ingested: Decimal = Field(default=Decimal("0.5000"))
    log_price_per_million_records: Decimal = Field(default=Decimal("0.2500"))
    log_storage_enabled: bool = True
    log_price_per_gb_month_storage: Decimal = Field(default=Decimal("0.0300"))
    log_retention_days: int = Field(default=30, ge=1, le=3650)
    log_metadata_overhead_bytes: int = Field(default=160, ge=0, le=4096)
    log_storage_to_ingestion_ratio: Decimal = Field(default=Decimal("0.35"))

    # Traces
    trace_billing_model: Literal["per_gb_ingested", "per_million_spans"] = "per_gb_ingested"
    trace_price_per_gb_ingested: Decimal = Field(default=Decimal("0.5000"))
    trace_price_per_million_spans: Decimal = Field(default=Decimal("0.4000"))
    trace_storage_enabled: bool = True
    trace_price_per_gb_month_storage: Decimal = Field(default=Decimal("0.0300"))
    trace_retention_days: int = Field(default=14, ge=1, le=3650)
    trace_bytes_per_span_estimate: int = Field(default=512, ge=32, le=65536)
    trace_storage_to_ingestion_ratio: Decimal = Field(default=Decimal("0.40"))

    @field_validator("currency")
    @classmethod
    def _val_currency(cls, value: str) -> str:
        return validate_currency_code(value)

    @field_validator(
        "metric_price_per_active_series_month",
        "metric_price_per_million_samples",
        "metric_price_per_gb_month_storage",
        "log_price_per_gb_ingested",
        "log_price_per_million_records",
        "log_price_per_gb_month_storage",
        "trace_price_per_gb_ingested",
        "trace_price_per_million_spans",
        "trace_price_per_gb_month_storage",
        mode="before",
    )
    @classmethod
    def _val_non_neg_decimal(cls, value: object) -> Decimal:
        return require_non_negative(value, field_name="pricing_rate")

    @field_validator(
        "log_storage_to_ingestion_ratio", "trace_storage_to_ingestion_ratio", mode="before"
    )
    @classmethod
    def _val_ratio(cls, value: object) -> Decimal:
        return require_fraction(value, field_name="storage_to_ingestion_ratio")

    def snapshot_hash(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_default_pricing_spec(path: Path | None = None) -> PricingProfileSpec:
    """Load default illustrative pricing profile from YAML if present."""
    if path is None or not path.exists():
        return PricingProfileSpec()
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return PricingProfileSpec()
    return PricingProfileSpec.model_validate(raw)
