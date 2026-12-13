"""Typed domain models for the multi-signal telemetry waste detection engine."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

AnalysisStatus = Literal["pending", "running", "completed", "partial", "failed", "interrupted"]
SignalType = Literal["metrics", "logs", "traces"]
ProtectionStatus = Literal[
    "eligible_for_review", "protected", "unknown_eligibility", "insufficient_evidence"
]
AssessmentBand = Literal["low", "medium", "high"]
CompletenessLevel = Literal["complete", "sampled", "partial", "insufficient"]


class WasteFindingDomain(BaseModel):
    """Explainable, signal-specific telemetry waste or protection observation."""

    finding_key: str
    signal_type: SignalType
    finding_category: str
    service_id: str
    service_name: str
    service_namespace: str
    target_identifier: str
    title: str
    explanation: str
    observed_measurements: dict[str, Any] = Field(default_factory=dict)
    supporting_evidence: dict[str, Any] = Field(default_factory=dict)
    measurement_units: str
    sample_size: int = Field(ge=0)
    coverage: dict[str, Any] = Field(default_factory=dict)
    measurement_completeness: CompletenessLevel
    waste_severity: AssessmentBand
    confidence: AssessmentBand
    diagnostic_risk: AssessmentBand
    protection_status: ProtectionStatus
    protection_reasons: list[str] = Field(default_factory=list)
    potential_optimisation: str | None = None
    limitations: list[str] = Field(default_factory=list)


class SignalExecutionResult(BaseModel):
    """Output of a single signal analyser (metrics, logs, or traces)."""

    signal_type: SignalType
    available: bool = True
    warnings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    summary_stats: dict[str, Any] = Field(default_factory=dict)
    findings: list[WasteFindingDomain] = Field(default_factory=list)


class AnalysisRunSummaryDomain(BaseModel):
    """Unified multi-signal analysis result prior to persistence."""

    analysis_type: str = "waste_detection"
    requested_signals: list[SignalType]
    analysed_signals: list[SignalType] = Field(default_factory=list)
    requested_services: list[str] = Field(default_factory=list)
    services_analysed: list[str] = Field(default_factory=list)
    window_start: datetime
    window_end: datetime
    window_preset: str | None = None
    algorithm_version: str
    config_fingerprint: str
    started_at: datetime
    completed_at: datetime
    duration_ms: float
    status: AnalysisStatus
    source_availability: dict[str, str] = Field(default_factory=dict)
    summary_metrics: dict[str, Any] = Field(default_factory=dict)
    findings: list[WasteFindingDomain] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error_message: str | None = None
