"""Typed domain models for explainable recommendations, actions, and policy handoff."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

DiagnosticRiskLevel = Literal["low", "medium", "high", "unacceptable", "unknown"]
ReviewLifecycleStatus = Literal["open", "under_review", "dismissed", "superseded", "archived"]
ExecutionEligibilityStatus = Literal[
    "eligible_for_review",
    "deferred_degraded",
    "blocked_active_incident",
    "deferred_recovering",
    "blocked_insufficient_health",
    "blocked_diagnostic_protection",
    "blocked_incompatible_evidence",
    "stale",
    "manual_review_required",
]
PriorityTier = Literal["high", "medium", "low", "deferred_or_blocked"]
ProposedActionType = Literal[
    "drop_metric_label_at_source",
    "aggregate_metric_series",
    "reduce_repetitive_logs_at_source",
    "apply_collector_log_filter",
    "apply_tail_sampling_healthy_traces",
    "adjust_retention_days",
]


class ProposedActionSpec(BaseModel):
    """Typed, declarative, allowlisted proposed action for future policy management."""

    action_type: ProposedActionType
    target_signal: Literal["metrics", "logs", "traces"]
    target_service: str
    target_identifier: str
    proposed_parameter: dict[str, Any] = Field(default_factory=dict)
    required_protections: list[str] = Field(default_factory=list)
    validation_checks: list[str] = Field(default_factory=list)
    expected_impact: dict[str, Any] = Field(default_factory=dict)
    execution_prerequisites: list[str] = Field(default_factory=list)
    rollback_requirements: list[str] = Field(default_factory=list)
    requires_source_code_change: bool = False
    supports_collector_policy: bool = False


class ExplanationSections(BaseModel):
    """Structured deterministic explanation answering all 12 explainability questions."""

    summary: str
    observed: str
    inefficiency_reason: str
    affected_scope: str
    proposed_change: str
    projected_reduction: str
    financial_estimate: str
    assumptions: list[str] = Field(default_factory=list)
    diagnostic_risks: list[str] = Field(default_factory=list)
    preserved_telemetry: list[str] = Field(default_factory=list)
    eligibility_reason: str
    validation_steps: list[str] = Field(default_factory=list)
    rollback_guidance: str


class RecommendationDomain(BaseModel):
    """Complete explainable optimisation recommendation prior to persistence."""

    fingerprint: str
    category: str
    signal_type: Literal["metrics", "logs", "traces"]
    service_id: str
    service_name: str
    service_namespace: str
    target_identifier: str
    title: str
    problem_description: str
    proposed_optimisation: str
    analysis_run_id: str
    related_finding_ids: list[str] = Field(default_factory=list)
    cost_snapshot_id: str | None = None
    pricing_snapshot_id: str | None = None
    health_evaluation_id: str | None = None
    supporting_evidence: dict[str, Any] = Field(default_factory=dict)
    observed_quantities: dict[str, Any] = Field(default_factory=dict)
    projected_quantities: dict[str, Any] = Field(default_factory=dict)
    estimated_financial_impact: dict[str, Any] = Field(default_factory=dict)
    currency: str | None = None
    diagnostic_risk: DiagnosticRiskLevel
    risk_reasons: list[str] = Field(default_factory=list)
    evidence_confidence: Literal["low", "medium", "high"]
    eligibility_status: ExecutionEligibilityStatus
    eligibility_reasons: list[str] = Field(default_factory=list)
    priority_tier: PriorityTier
    priority_score: float
    protection_constraints: list[str] = Field(default_factory=list)
    proposed_action: ProposedActionSpec
    explanation: ExplanationSections
    freshness: dict[str, Any] = Field(default_factory=dict)
    algorithm_version: str
    config_fingerprint: str


class PolicyHandoffContract(BaseModel):
    """Typed read-only handoff contract for future Command 13 Policy Management."""

    recommendation_id: str
    recommendation_version: int
    proposed_action: ProposedActionSpec
    target_scope: dict[str, str]
    eligibility_status: ExecutionEligibilityStatus
    review_status: ReviewLifecycleStatus
    required_protections: list[str]
    diagnostic_risk: DiagnosticRiskLevel
    validation_checks: list[str]
    expected_impact: dict[str, Any]
    evidence_references: dict[str, Any]
    pricing_snapshot_id: str | None = None
    health_evaluation_id: str | None = None
    freshness: dict[str, Any] = Field(default_factory=dict)
    rollback_requirements: list[str] = Field(default_factory=list)
    handoff_note: str = (
        "Command 13 must independently revalidate health, freshness, "
        "and protections before approval."
    )
    generated_at: datetime
