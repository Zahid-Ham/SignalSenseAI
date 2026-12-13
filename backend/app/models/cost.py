"""SQLAlchemy ORM models for persisted cost snapshots and savings estimates."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class CostSnapshotRecord(Base):
    """Persisted telemetry cost snapshot with immutable pricing snapshot reference."""

    __tablename__ = "cost_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    pricing_profile_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("pricing_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    pricing_snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("pricing_snapshots.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    analysis_run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("analysis_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    service_namespace: Mapped[str | None] = mapped_column(String(128), nullable=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_preset: Mapped[str | None] = mapped_column(String(32), nullable=True)
    observation_seconds: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    is_illustrative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    completeness: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    observed_window_total_cost: Mapped[str | None] = mapped_column(String(32), nullable=True)
    daily_total_cost: Mapped[str | None] = mapped_column(String(32), nullable=True)
    monthly_total_cost: Mapped[str | None] = mapped_column(String(32), nullable=True)
    unattributed_monthly_cost: Mapped[str] = mapped_column(String(32), nullable=False, default="0")
    components_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    signal_breakdown_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    service_attributions_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    provenance_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    warnings_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    algorithm_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )


class SavingsEstimateRecord(Base):
    """Persisted savings estimate linked to a cost snapshot and waste analysis run."""

    __tablename__ = "savings_estimates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    cost_snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("cost_snapshots.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    analysis_run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("analysis_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    pricing_snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("pricing_snapshots.id", ondelete="RESTRICT"),
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    baseline_monthly_cost: Mapped[str] = mapped_column(String(32), nullable=False)
    conservative_monthly_savings: Mapped[str] = mapped_column(String(32), nullable=False)
    base_monthly_savings: Mapped[str] = mapped_column(String(32), nullable=False)
    optimistic_monthly_savings: Mapped[str] = mapped_column(String(32), nullable=False)
    protected_findings_excluded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    eligible_findings_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    calculation_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )
