"""Validated configuration and freshness rules for the recommendation engine."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class RecommendationThresholds(BaseModel):
    """Configurable heuristics, freshness caps, and ranking weights."""

    algorithm_version: str = Field(default="1.0.0", min_length=1, max_length=32)
    max_analysis_age_minutes: int = Field(default=60, ge=1, le=10080)
    max_cost_age_minutes: int = Field(default=60, ge=1, le=10080)
    max_health_age_minutes: int = Field(default=10, ge=1, le=1440)
    max_recommendations_per_run: int = Field(default=50, ge=1, le=500)
    default_log_reduction_fraction: float = Field(default=0.70, gt=0.0, le=0.95)
    default_healthy_trace_retention_fraction: float = Field(default=0.25, ge=0.05, le=1.0)

    def config_fingerprint(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_recommendation_thresholds(path: Path | None = None) -> RecommendationThresholds:
    """Load recommendations section from YAML if present, else use defaults."""
    if path is None or not path.exists():
        return RecommendationThresholds()
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return RecommendationThresholds()
    section = raw.get("recommendations", raw)
    if not isinstance(section, dict):
        return RecommendationThresholds()
    return RecommendationThresholds.model_validate(section)
