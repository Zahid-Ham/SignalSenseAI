"""Pydantic request and response schemas for explainable recommendations."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.intelligence.recommendations.models import (
    DiagnosticRiskLevel,
    ExecutionEligibilityStatus,
    PolicyHandoffContract,
    PriorityTier,
    ReviewLifecycleStatus,
)


class RecommendationGenerateRequest(BaseModel):
    """Validated request payload for generating recommendations from persisted evidence."""

    analysis_run_id: str | None = None
    cost_snapshot_id: str | None = None
    service_id: str | None = None


class RecommendationReviewRequest(BaseModel):
    """Validated request to mark a recommendation under review."""

    review_notes: str = Field(default="", max_length=1000)


class RecommendationDismissRequest(BaseModel):
    """Validated request to dismiss a recommendation with a documented reason."""

    dismissal_reason: str = Field(min_length=3, max_length=500)
    review_notes: str = Field(default="", max_length=1000)


class RecommendationResponse(BaseModel):
    id: str
    generation_run_id: str
    fingerprint: str
    version: int
    category: str
    signal_type: str
    service_id: str
    service_name: str
    service_namespace: str
    target_identifier: str
    title: str
    problem_description: str
    proposed_optimisation: str
    analysis_run_id: str
    related_finding_ids: list[str]
    cost_snapshot_id: str | None = None
    pricing_snapshot_id: str | None = None
    health_evaluation_id: str | None = None
    supporting_evidence: dict[str, Any]
    observed_quantities: dict[str, Any]
    projected_quantities: dict[str, Any]
    estimated_financial_impact: dict[str, Any]
    currency: str | None = None
    diagnostic_risk: DiagnosticRiskLevel | str
    risk_reasons: list[str]
    evidence_confidence: str
    eligibility_status: ExecutionEligibilityStatus | str
    eligibility_reasons: list[str]
    review_status: ReviewLifecycleStatus | str
    priority_tier: PriorityTier | str
    priority_score: float
    protection_constraints: list[str]
    proposed_action: dict[str, Any]
    explanation: dict[str, Any]
    freshness: dict[str, Any]
    dismissal_reason: str | None = None
    review_notes: str | None = None
    algorithm_version: str
    config_fingerprint: str
    last_evaluated_at: datetime
    created_at: datetime
    updated_at: datetime


class RecommendationListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    recommendations: list[RecommendationResponse]


class RecommendationRunResponse(BaseModel):
    id: str
    analysis_run_id: str
    cost_snapshot_id: str | None = None
    health_evaluation_id: str | None = None
    total_generated: int
    eligible_count: int
    deferred_count: int
    blocked_count: int
    manual_review_count: int
    duration_ms: float | None = None
    status: str
    warnings: list[str]
    algorithm_version: str
    config_fingerprint: str
    created_at: datetime


class RecommendationRunListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    runs: list[RecommendationRunResponse]


class RecommendationEventResponse(BaseModel):
    id: str
    recommendation_id: str
    event_type: str
    from_review_status: str | None = None
    to_review_status: str
    eligibility_status: str
    notes: str
    occurred_at: datetime


class RecommendationSummaryResponse(BaseModel):
    total_current: int
    eligible_count: int
    deferred_count: int
    blocked_count: int
    manual_review_count: int
    stale_count: int
    by_signal: dict[str, int]
    by_risk: dict[str, int]
    highest_priority_eligible_id: str | None = None
    latest_generation_at: datetime | None = None


__all__ = [
    "PolicyHandoffContract",
    "RecommendationDismissRequest",
    "RecommendationEventResponse",
    "RecommendationGenerateRequest",
    "RecommendationListResponse",
    "RecommendationResponse",
    "RecommendationReviewRequest",
    "RecommendationRunListResponse",
    "RecommendationRunResponse",
    "RecommendationSummaryResponse",
]
