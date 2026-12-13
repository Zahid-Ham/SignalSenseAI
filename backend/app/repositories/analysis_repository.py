"""Repository for persisting and querying analysis runs and waste findings."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.analysis import AnalysisRunRecord, WasteFindingRecord


class AnalysisRepository:
    """Synchronous SQLAlchemy data access for analysis runs and findings."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_run(self, run: AnalysisRunRecord) -> AnalysisRunRecord:
        self._session.add(run)
        self._session.flush()
        return run

    def add_findings(self, findings: list[WasteFindingRecord]) -> None:
        if findings:
            self._session.add_all(findings)
            self._session.flush()

    def get_run(self, analysis_id: str) -> AnalysisRunRecord | None:
        return self._session.get(AnalysisRunRecord, analysis_id)

    def get_finding(self, finding_id: str) -> WasteFindingRecord | None:
        return self._session.get(WasteFindingRecord, finding_id)

    def list_runs(
        self,
        *,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[AnalysisRunRecord], int]:
        stmt = select(AnalysisRunRecord)
        count_stmt = select(func.count()).select_from(AnalysisRunRecord)
        if status:
            stmt = stmt.where(AnalysisRunRecord.status == status)
            count_stmt = count_stmt.where(AnalysisRunRecord.status == status)

        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(AnalysisRunRecord.created_at.desc()).limit(limit).offset(offset)
            ).scalars()
        )
        return rows, total

    def list_findings(
        self,
        *,
        analysis_run_id: str | None = None,
        service_id: str | None = None,
        signal_type: str | None = None,
        finding_category: str | None = None,
        confidence: str | None = None,
        diagnostic_risk: str | None = None,
        protection_status: str | None = None,
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[WasteFindingRecord], int]:
        stmt = select(WasteFindingRecord)
        count_stmt = select(func.count()).select_from(WasteFindingRecord)

        filters = []
        if analysis_run_id:
            filters.append(WasteFindingRecord.analysis_run_id == analysis_run_id)
        if service_id:
            filters.append(WasteFindingRecord.service_id == service_id)
        if signal_type:
            filters.append(WasteFindingRecord.signal_type == signal_type)
        if finding_category:
            filters.append(WasteFindingRecord.finding_category == finding_category)
        if confidence:
            filters.append(WasteFindingRecord.confidence == confidence)
        if diagnostic_risk:
            filters.append(WasteFindingRecord.diagnostic_risk == diagnostic_risk)
        if protection_status:
            filters.append(WasteFindingRecord.protection_status == protection_status)
        if created_after:
            filters.append(WasteFindingRecord.created_at >= created_after)
        if created_before:
            filters.append(WasteFindingRecord.created_at <= created_before)

        for cond in filters:
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(WasteFindingRecord.created_at.desc(), WasteFindingRecord.id.asc())
                .limit(limit)
                .offset(offset)
            ).scalars()
        )
        return rows, total
