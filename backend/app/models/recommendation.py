"""SQLAlchemy ORM models for explainable recommendations, generation runs, and audit events."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class RecommendationRunRecord(Base):
    """Persisted metadata for a recommendation generation run."""

    __tablename__ = "recommendation_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cost_snapshot_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("cost_snapshots.id", ondelete="SET NULL"), nullable=True
    )
    health_evaluation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("detection_evaluations.id", ondelete="SET NULL"), nullable=True
    )
    total_generated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    eligible_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    deferred_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    blocked_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    manual_review_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
    warnings: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    algorithm_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )


class RecommendationRecord(Base):
    """Persisted explainable optimisation recommendation with separate review & eligibility."""

    __tablename__ = "recommendations"
    __table_args__ = (Index("ix_recommendations_fp_review", "fingerprint", "review_status"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    generation_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("recommendation_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    signal_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    service_id: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    service_name: Mapped[str] = mapped_column(String(128), nullable=False)
    service_namespace: Mapped[str] = mapped_column(String(128), nullable=False)
    target_identifier: Mapped[str] = mapped_column(String(256), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    problem_description: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_optimisation: Mapped[str] = mapped_column(Text, nullable=False)

    analysis_run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    related_finding_ids_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    cost_snapshot_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("cost_snapshots.id", ondelete="SET NULL"), nullable=True
    )
    pricing_snapshot_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("pricing_snapshots.id", ondelete="SET NULL"), nullable=True
    )
    health_evaluation_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("detection_evaluations.id", ondelete="SET NULL"), nullable=True
    )

    supporting_evidence_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    observed_quantities_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    projected_quantities_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    estimated_financial_impact_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True)

    diagnostic_risk: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    risk_reasons_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    evidence_confidence: Mapped[str] = mapped_column(String(16), nullable=False)
    eligibility_status: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    eligibility_reasons_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="open", index=True
    )
    priority_tier: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    priority_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    protection_constraints_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    proposed_action_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    explanation_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    freshness_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    dismissal_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    algorithm_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    last_evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    events: Mapped[list[RecommendationReviewEventRecord]] = relationship(
        back_populates="recommendation",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class RecommendationReviewEventRecord(Base):
    """Audit trail of recommendation generation, reevaluation, review, and dismissal."""

    __tablename__ = "recommendation_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    recommendation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("recommendations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_review_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_review_status: Mapped[str] = mapped_column(String(32), nullable=False)
    eligibility_status: Mapped[str] = mapped_column(String(64), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )

    recommendation: Mapped[RecommendationRecord] = relationship(back_populates="events")
