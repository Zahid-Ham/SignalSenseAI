"""REST API endpoint for append-only Audit History (Command 13)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_audit_service
from app.services.audit_service import AuditService

router = APIRouter(prefix="/audit", tags=["audit"])
AuditDep = Annotated[AuditService, Depends(get_audit_service)]


@router.get("")
def list_audit_events(
    service: AuditDep,
    event_type: str | None = Query(default=None),
    policy_id: str | None = Query(default=None),
    outcome: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return service.list_events(
        event_type=event_type,
        policy_id=policy_id,
        outcome=outcome,
        limit=limit,
        offset=offset,
    )
