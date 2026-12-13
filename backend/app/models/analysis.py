"""SQLAlchemy ORM models for persisted waste-detection analysis runs and findings."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class AnalysisRunRecord(Base):
    """Persisted metadata and summary for a multi-signal telemetry analysis run."""

    __tablename__ = "analysis_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    analysis_type: Mapped[str] = mapped_column(
        String(64), nullable=False, default="waste_detection"
    )
    requested_signals: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    requested_services: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    service_namespace: Mapped[str | None] = mapped_column(String(128), nullable=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_preset: Mapped[str | None] = mapped_column(String(32), nullable=True)
    algorithm_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    thresholds_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_availability: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
    summary_metrics: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    findings_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    warnings: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )

    findings: Mapped[list[WasteFindingRecord]] = relationship(
        back_populates="analysis_run",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class WasteFindingRecord(Base):
    """Persisted explainable telemetry waste or protection finding."""

    __tablename__ = "waste_findings"
    __table_args__ = (
        Index("ix_waste_findings_run_signal", "analysis_run_id", "signal_type"),
        Index("ix_waste_findings_service_cat", "service_id", "finding_category"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("analysis_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    finding_key: Mapped[str] = mapped_column(String(256), nullable=False)
    signal_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    finding_category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    service_id: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    service_name: Mapped[str] = mapped_column(String(128), nullable=False)
    service_namespace: Mapped[str] = mapped_column(String(128), nullable=False)
    target_identifier: Mapped[str] = mapped_column(String(256), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    observed_measurements: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    supporting_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    measurement_units: Mapped[str] = mapped_column(String(64), nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coverage: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    measurement_completeness: Mapped[str] = mapped_column(String(32), nullable=False)
    waste_severity: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    diagnostic_risk: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    protection_status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    protection_reasons: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    potential_optimisation: Mapped[str | None] = mapped_column(Text, nullable=True)
    limitations: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )

    analysis_run: Mapped[AnalysisRunRecord] = relationship(back_populates="findings")
