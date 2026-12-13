"""Append-only repository for audit events."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit import AuditEventRecord


class AuditRepository:
    """Provides append-only write and filtered paginated read for AuditEventRecord."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def append(
        self,
        *,
        event_type: str,
        actor: str,
        entity_type: str,
        entity_id: str,
        outcome: str,
        summary: str,
        policy_id: str | None = None,
        policy_version: int | None = None,
        deployment_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditEventRecord:
        record = AuditEventRecord(
            id=str(uuid.uuid4()),
            event_type=event_type,
            actor=actor,
            entity_type=entity_type,
            entity_id=entity_id,
            policy_id=policy_id,
            policy_version=policy_version,
            deployment_id=deployment_id,
            outcome=outcome,
            summary=summary,
            details_json=details or {},
        )
        self._session.add(record)
        self._session.flush()
        return record

    def list_events(
        self,
        *,
        event_type: str | None = None,
        policy_id: str | None = None,
        outcome: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AuditEventRecord], int]:
        stmt = select(AuditEventRecord)
        count_stmt = select(func.count()).select_from(AuditEventRecord)
        if event_type:
            stmt = stmt.where(AuditEventRecord.event_type == event_type)
            count_stmt = count_stmt.where(AuditEventRecord.event_type == event_type)
        if policy_id:
            stmt = stmt.where(AuditEventRecord.policy_id == policy_id)
            count_stmt = count_stmt.where(AuditEventRecord.policy_id == policy_id)
        if outcome:
            stmt = stmt.where(AuditEventRecord.outcome == outcome)
            count_stmt = count_stmt.where(AuditEventRecord.outcome == outcome)
        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(AuditEventRecord.created_at.desc()).limit(limit).offset(offset)
            )
            .scalars()
            .all()
        )
        return rows, total
