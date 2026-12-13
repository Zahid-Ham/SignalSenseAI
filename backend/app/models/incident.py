"""SQLAlchemy ORM models for incidents, timelines, service health, and evaluations."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DetectionEvaluationRecord(Base):
    """Persisted metadata and summary for each incident-detection evaluation run."""

    __tablename__ = "detection_evaluations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    services_evaluated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    successful_observations: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    missing_observations: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    baseline_ready_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    anomalies_detected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    incidents_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    incidents_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    incidents_resolved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    warnings: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )


class ServiceHealthSnapshotRecord(Base):
    """Persisted per-service health observation and state transition record."""

    __tablename__ = "service_health_snapshots"
    __table_args__ = (Index("ix_service_health_svc_obs", "service_id", "observed_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    evaluation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("detection_evaluations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    service_id: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    service_name: Mapped[str] = mapped_column(String(128), nullable=False)
    service_namespace: Mapped[str] = mapped_column(String(128), nullable=False)
    health_state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    previous_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    state_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    request_count: Mapped[float | None] = mapped_column(Float, nullable=True)
    request_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    technical_failure_count: Mapped[float | None] = mapped_column(Float, nullable=True)
    technical_error_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    business_decline_count: Mapped[float | None] = mapped_column(Float, nullable=True)
    business_decline_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    p50_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p95_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p99_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    histogram_observations: Mapped[float | None] = mapped_column(Float, nullable=True)
    data_freshness_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    completeness: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[str] = mapped_column(String(16), nullable=False)
    active_anomaly_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active_incident_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    warnings: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )


class IncidentRecord(Base):
    """Persisted service incident with deduplication fingerprint and lifecycle state."""

    __tablename__ = "incidents"
    __table_args__ = (Index("ix_incidents_fp_state", "fingerprint", "lifecycle_state"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    service_id: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    service_name: Mapped[str] = mapped_column(String(128), nullable=False)
    service_namespace: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    lifecycle_state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    first_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latest_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recovery_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consecutive_abnormal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    consecutive_healthy: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    affected_services: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    correlation_group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    suspected_originating_service: Mapped[str | None] = mapped_column(String(256), nullable=True)
    evidence_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    timeline_events: Mapped[list[IncidentTimelineEventRecord]] = relationship(
        back_populates="incident",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class IncidentTimelineEventRecord(Base):
    """Persisted state transition or severity change event in an incident's lifecycle."""

    __tablename__ = "incident_timeline_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    incident_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    metrics_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )

    incident: Mapped[IncidentRecord] = relationship(back_populates="timeline_events")
