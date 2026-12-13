"""Repository for incidents, timeline events, service health snapshots, and evaluations."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.incident import (
    DetectionEvaluationRecord,
    IncidentRecord,
    IncidentTimelineEventRecord,
    ServiceHealthSnapshotRecord,
)


class IncidentRepository:
    """Synchronous SQLAlchemy data access for incident detection persistence."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_evaluation(self, rec: DetectionEvaluationRecord) -> DetectionEvaluationRecord:
        self._session.add(rec)
        self._session.flush()
        return rec

    def get_latest_evaluation(self) -> DetectionEvaluationRecord | None:
        stmt = select(DetectionEvaluationRecord).order_by(
            DetectionEvaluationRecord.created_at.desc()
        )
        return self._session.execute(stmt).scalars().first()

    def list_evaluations(
        self, *, limit: int = 20, offset: int = 0
    ) -> tuple[list[DetectionEvaluationRecord], int]:
        total = int(
            self._session.execute(
                select(func.count()).select_from(DetectionEvaluationRecord)
            ).scalar_one()
        )
        rows = list(
            self._session.execute(
                select(DetectionEvaluationRecord)
                .order_by(DetectionEvaluationRecord.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).scalars()
        )
        return rows, total

    def add_health_snapshots(self, snaps: list[ServiceHealthSnapshotRecord]) -> None:
        if snaps:
            self._session.add_all(snaps)
            self._session.flush()

    def get_latest_health_per_service(self) -> list[ServiceHealthSnapshotRecord]:
        latest_eval = self.get_latest_evaluation()
        if latest_eval is None:
            return []
        stmt = (
            select(ServiceHealthSnapshotRecord)
            .where(ServiceHealthSnapshotRecord.evaluation_id == latest_eval.id)
            .order_by(ServiceHealthSnapshotRecord.service_id.asc())
        )
        return list(self._session.execute(stmt).scalars())

    def get_latest_service_health(self, service_id: str) -> ServiceHealthSnapshotRecord | None:
        stmt = (
            select(ServiceHealthSnapshotRecord)
            .where(ServiceHealthSnapshotRecord.service_id == service_id)
            .order_by(ServiceHealthSnapshotRecord.observed_at.desc())
        )
        return self._session.execute(stmt).scalars().first()

    def get_historical_health_for_baseline(
        self, *, service_id: str, since: datetime, limit: int = 60
    ) -> list[ServiceHealthSnapshotRecord]:
        stmt = (
            select(ServiceHealthSnapshotRecord)
            .where(
                ServiceHealthSnapshotRecord.service_id == service_id,
                ServiceHealthSnapshotRecord.observed_at >= since,
                ServiceHealthSnapshotRecord.health_state.notin_(["incident", "degraded"]),
                ServiceHealthSnapshotRecord.completeness.in_(["complete", "partial"]),
            )
            .order_by(ServiceHealthSnapshotRecord.observed_at.desc())
            .limit(limit)
        )
        return list(self._session.execute(stmt).scalars())

    def get_open_incident_by_fingerprint(self, fingerprint: str) -> IncidentRecord | None:
        stmt = (
            select(IncidentRecord)
            .where(
                IncidentRecord.fingerprint == fingerprint,
                IncidentRecord.lifecycle_state.in_(["pending", "active", "recovering"]),
            )
            .order_by(IncidentRecord.created_at.desc())
        )
        return self._session.execute(stmt).scalars().first()

    def list_open_incidents(self) -> list[IncidentRecord]:
        stmt = (
            select(IncidentRecord)
            .where(IncidentRecord.lifecycle_state.in_(["pending", "active", "recovering"]))
            .order_by(IncidentRecord.latest_observed_at.desc())
        )
        return list(self._session.execute(stmt).scalars())

    def create_incident(self, rec: IncidentRecord) -> IncidentRecord:
        self._session.add(rec)
        self._session.flush()
        return rec

    def add_timeline_event(self, ev: IncidentTimelineEventRecord) -> IncidentTimelineEventRecord:
        self._session.add(ev)
        self._session.flush()
        return ev

    def get_incident(self, incident_id: str) -> IncidentRecord | None:
        return self._session.get(IncidentRecord, incident_id)

    def get_timeline(self, incident_id: str) -> list[IncidentTimelineEventRecord]:
        stmt = (
            select(IncidentTimelineEventRecord)
            .where(IncidentTimelineEventRecord.incident_id == incident_id)
            .order_by(IncidentTimelineEventRecord.occurred_at.asc())
        )
        return list(self._session.execute(stmt).scalars())

    def list_incidents(
        self,
        *,
        service_id: str | None = None,
        severity: str | None = None,
        lifecycle_state: str | None = None,
        category: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[IncidentRecord], int]:
        stmt = select(IncidentRecord)
        count_stmt = select(func.count()).select_from(IncidentRecord)

        filters = []
        if service_id:
            filters.append(IncidentRecord.service_id == service_id)
        if severity:
            filters.append(IncidentRecord.severity == severity)
        if lifecycle_state:
            filters.append(IncidentRecord.lifecycle_state == lifecycle_state)
        if category:
            filters.append(IncidentRecord.category == category)
        if start:
            filters.append(IncidentRecord.latest_observed_at >= start)
        if end:
            filters.append(IncidentRecord.latest_observed_at <= end)

        for cond in filters:
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(IncidentRecord.latest_observed_at.desc()).limit(limit).offset(offset)
            ).scalars()
        )
        return rows, total
