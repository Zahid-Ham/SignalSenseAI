"""Repository for persisted cost snapshots and savings estimates."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.cost import CostSnapshotRecord, SavingsEstimateRecord


class CostRepository:
    """Synchronous SQLAlchemy data access for cost snapshots and savings estimates."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_snapshot(self, rec: CostSnapshotRecord) -> CostSnapshotRecord:
        self._session.add(rec)
        self._session.flush()
        return rec

    def create_savings(self, rec: SavingsEstimateRecord) -> SavingsEstimateRecord:
        self._session.add(rec)
        self._session.flush()
        return rec

    def get_snapshot(self, snapshot_id: str) -> CostSnapshotRecord | None:
        return self._session.get(CostSnapshotRecord, snapshot_id)

    def get_latest_snapshot(self) -> CostSnapshotRecord | None:
        stmt = select(CostSnapshotRecord).order_by(CostSnapshotRecord.created_at.desc())
        return self._session.execute(stmt).scalars().first()

    def get_latest_savings(
        self, cost_snapshot_id: str | None = None
    ) -> SavingsEstimateRecord | None:
        stmt = select(SavingsEstimateRecord)
        if cost_snapshot_id:
            stmt = stmt.where(SavingsEstimateRecord.cost_snapshot_id == cost_snapshot_id)
        stmt = stmt.order_by(SavingsEstimateRecord.created_at.desc())
        return self._session.execute(stmt).scalars().first()

    def list_snapshots(
        self,
        *,
        pricing_profile_id: str | None = None,
        analysis_run_id: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[CostSnapshotRecord], int]:
        stmt = select(CostSnapshotRecord)
        count_stmt = select(func.count()).select_from(CostSnapshotRecord)
        if pricing_profile_id:
            stmt = stmt.where(CostSnapshotRecord.pricing_profile_id == pricing_profile_id)
            count_stmt = count_stmt.where(
                CostSnapshotRecord.pricing_profile_id == pricing_profile_id
            )
        if analysis_run_id:
            stmt = stmt.where(CostSnapshotRecord.analysis_run_id == analysis_run_id)
            count_stmt = count_stmt.where(CostSnapshotRecord.analysis_run_id == analysis_run_id)

        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(CostSnapshotRecord.created_at.desc()).limit(limit).offset(offset)
            ).scalars()
        )
        return rows, total
