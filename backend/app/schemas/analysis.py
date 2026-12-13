"""Pydantic request and response schemas for waste-detection analysis runs and findings."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.intelligence.waste_detection.models import (
    AnalysisStatus,
    AssessmentBand,
    CompletenessLevel,
    ProtectionStatus,
    SignalType,
)


class AnalysisRunCreateRequest(BaseModel):
    """Validated request payload for triggering a bounded on-demand waste analysis."""

    signals: list[SignalType] = Field(
        default_factory=lambda: ["metrics", "logs", "traces"],
        min_length=1,
        max_length=3,
    )
    service_names: list[str] | None = Field(default=None, max_length=25)
    service_namespace: str | None = Field(default=None, min_length=1, max_length=128)
    window: str = Field(default="15m")
    start: datetime | None = None
    end: datetime | None = None

    @field_validator("service_names")
    @classmethod
    def _validate_service_names(cls, names: list[str] | None) -> list[str] | None:
        if names is None:
            return None
        cleaned: list[str] = []
        for raw in names:
            item = raw.strip()
            if (
                not item
                or item.startswith("<")
                or any(c in item for c in (" ", "/", "\\", "{", "}"))
            ):
                raise ValueError(f"Invalid service name: {raw!r}")
            cleaned.append(item)
        return list(dict.fromkeys(cleaned))

    @field_validator("service_namespace")
    @classmethod
    def _validate_namespace(cls, ns: str | None) -> str | None:
        if ns is None:
            return None
        cleaned = ns.strip()
        if not cleaned or any(c in cleaned for c in (" ", "/", "\\", "{", "}")):
            raise ValueError(f"Invalid service_namespace: {ns!r}")
        return cleaned


class WasteFindingResponse(BaseModel):
    """Persisted waste finding API representation."""

    id: str
    analysis_run_id: str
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
    sample_size: int
    coverage: dict[str, Any] = Field(default_factory=dict)
    measurement_completeness: CompletenessLevel | str
    waste_severity: AssessmentBand | str
    confidence: AssessmentBand | str
    diagnostic_risk: AssessmentBand | str
    protection_status: ProtectionStatus | str
    protection_reasons: list[str] = Field(default_factory=list)
    potential_optimisation: str | None = None
    limitations: list[str] = Field(default_factory=list)
    created_at: datetime


class AnalysisRunResponse(BaseModel):
    """Persisted analysis run metadata and summary."""

    id: str
    analysis_type: str
    requested_signals: list[str]
    requested_services: list[str]
    service_namespace: str | None = None
    window_start: datetime
    window_end: datetime
    window_preset: str | None = None
    algorithm_version: str
    config_fingerprint: str
    status: AnalysisStatus | str
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: float | None = None
    source_availability: dict[str, str] = Field(default_factory=dict)
    summary_metrics: dict[str, Any] = Field(default_factory=dict)
    findings_count: int
    warnings: list[str] = Field(default_factory=list)
    error_message: str | None = None
    created_at: datetime


class AnalysisRunDetailResponse(AnalysisRunResponse):
    """Analysis run response including its persisted findings."""

    findings: list[WasteFindingResponse] = Field(default_factory=list)


class AnalysisRunListResponse(BaseModel):
    """Paginated list of analysis runs."""

    total: int
    limit: int
    offset: int
    runs: list[AnalysisRunResponse]


class WasteFindingListResponse(BaseModel):
    """Paginated and filtered list of waste findings."""

    total: int
    limit: int
    offset: int
    findings: list[WasteFindingResponse]
