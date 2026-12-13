"""Pydantic API schemas for the Before-and-After Evaluation Engine (Command 15)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.intelligence.evaluation.models import ExperimentType


class CreateEvaluationRequest(BaseModel):
    """Create a pending evaluation experiment definition (does not mutate live infra on POST)."""

    name: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=5, max_length=1000)
    experiment_type: ExperimentType = "baseline_vs_optimised"
    scenario_name: Literal[
        "normal_traffic",
        "flash_sale",
        "payment_failure",
        "latency_spike",
        "high_cardinality",
        "log_overload",
        "combined_incident",
    ] = "log_overload"
    seed: int = Field(default=1501, ge=1, le=2_147_483_647)
    policy_id: str | None = None


class EvaluationSummaryItem(BaseModel):
    id: str
    name: str
    description: str
    experiment_type: str
    scenario_name: str
    seed: int
    status: str
    baseline_config_hash: str | None = None
    optimised_config_hash: str | None = None
    policy_id: str | None = None
    deployment_id: str | None = None
    created_at: datetime
    completed_at: datetime | None = None
    operator_command: str | None = None


class EvaluationDetailResponse(EvaluationSummaryItem):
    scenario_version: str
    workload_plan_hash: str | None = None
    pricing_snapshot_id: str | None = None
    baseline_snapshot: dict[str, Any] = Field(default_factory=dict)
    optimised_snapshot: dict[str, Any] = Field(default_factory=dict)
    comparability: dict[str, Any] = Field(default_factory=dict)
    comparison: dict[str, Any] = Field(default_factory=dict)
    retention: list[dict[str, Any]] = Field(default_factory=list)
    financial: dict[str, Any] = Field(default_factory=dict)
    governor: dict[str, Any] = Field(default_factory=dict)
    overhead: dict[str, Any] = Field(default_factory=dict)
    report_paths: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    algorithm_version: str
    started_at: datetime | None = None
