"""Audit service for recording and querying policy and deployment audit events."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.repositories.audit_repository import AuditRepository


class AuditService:
    """Append-only audit event recorder and query service."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def record(
        self,
        session: Session,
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
    ) -> None:
        repo = AuditRepository(session)
        repo.append(
            event_type=event_type,
            actor=actor,
            entity_type=entity_type,
            entity_id=entity_id,
            outcome=outcome,
            summary=summary,
            policy_id=policy_id,
            policy_version=policy_version,
            deployment_id=deployment_id,
            details=details,
        )

    def list_events(
        self,
        *,
        event_type: str | None = None,
        policy_id: str | None = None,
        outcome: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            repo = AuditRepository(session)
            rows, total = repo.list_events(
                event_type=event_type,
                policy_id=policy_id,
                outcome=outcome,
                limit=limit,
                offset=offset,
            )
            return {
                "items": [
                    {
                        "id": r.id,
                        "event_type": r.event_type,
                        "actor": r.actor,
                        "entity_type": r.entity_type,
                        "entity_id": r.entity_id,
                        "policy_id": r.policy_id,
                        "policy_version": r.policy_version,
                        "deployment_id": r.deployment_id,
                        "outcome": r.outcome,
                        "summary": r.summary,
                        "details": r.details_json,
                        "created_at": r.created_at,
                    }
                    for r in rows
                ],
                "total": total,
                "limit": limit,
                "offset": offset,
                "note": "Local SQLite audit history is append-only via the API; not tamper-proof.",
            }
