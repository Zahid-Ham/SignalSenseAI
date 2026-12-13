"""SQLAlchemy ORM models for Before-and-After Evaluation Engine (Command 15)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class EvaluationRecord(Base):
    """Persisted reproducible evaluation experiment and structured results."""

    __tablename__ = "evaluations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    experiment_type: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    scenario_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    scenario_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    workload_plan_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(48), nullable=False, default="pending", index=True)
    baseline_config_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    optimised_config_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    policy_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    deployment_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pricing_snapshot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    baseline_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    optimised_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    comparability_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    comparison_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    retention_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    financial_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    governor_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    overhead_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    report_paths_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    errors_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    warnings_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    limitations_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    algorithm_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
