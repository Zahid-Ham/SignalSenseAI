"""Repository for Budget Governor state, budgets, authorisations, decisions, and transitions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.intelligence.budget_governor.config import BudgetConfig, GovernorConfig
from app.intelligence.budget_governor.governor import GovernorDecision
from app.models.governor import (
    GovernorBudgetExceptionRecord,
    GovernorBudgetRecord,
    GovernorDecisionRecord,
    GovernorManualOverrideRecord,
    GovernorProfileAuthorisationRecord,
    GovernorStateRecord,
    GovernorTransitionRecord,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class GovernorRepository:
    """Data-access layer for Budget Governor persistence."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_state(self) -> GovernorStateRecord | None:
        return self._session.get(GovernorStateRecord, "singleton")

    def get_budget(self) -> GovernorBudgetRecord | None:
        return self._session.get(GovernorBudgetRecord, "default")

    def get_or_create_state(self) -> GovernorStateRecord:
        rec = self._session.get(GovernorStateRecord, "singleton")
        if rec is None:
            rec = GovernorStateRecord(
                id="singleton",
                settings_json=GovernorConfig().model_dump(mode="json"),
                operating_mode="baseline",
                verified_active_profile="baseline",
                desired_profile="baseline",
                hysteresis_json={},
            )
            self._session.add(rec)
            self._session.flush()
        return rec

    def get_or_create_budget(self) -> GovernorBudgetRecord:
        rec = self._session.get(GovernorBudgetRecord, "default")
        if rec is None:
            rec = GovernorBudgetRecord(
                id="default",
                budget_json=BudgetConfig().model_dump(mode="json"),
            )
            self._session.add(rec)
            self._session.flush()
        return rec

    def save_authorisation(
        self,
        *,
        profile_id: str,
        policy_id: str | None,
        policy_version: int | None,
        config_hash: str,
        allowed_directions: list[str],
        authorised_by: str,
        reason: str,
        expires_at: datetime,
    ) -> GovernorProfileAuthorisationRecord:
        # Deactivate prior authorisations for this profile_id
        existing = list(
            self._session.execute(
                select(GovernorProfileAuthorisationRecord).where(
                    GovernorProfileAuthorisationRecord.profile_id == profile_id,
                    GovernorProfileAuthorisationRecord.active.is_(True),
                )
            )
            .scalars()
            .all()
        )
        for row in existing:
            row.active = False
        rec = GovernorProfileAuthorisationRecord(
            id=str(uuid.uuid4()),
            profile_id=profile_id,
            policy_id=policy_id,
            policy_version=policy_version,
            config_hash=config_hash,
            allowed_directions_json=allowed_directions,
            authorised_by=authorised_by,
            reason=reason,
            active=True,
            expires_at=expires_at,
        )
        self._session.add(rec)
        self._session.flush()
        return rec

    def list_active_authorisations(self) -> list[GovernorProfileAuthorisationRecord]:
        return list(
            self._session.execute(
                select(GovernorProfileAuthorisationRecord).where(
                    GovernorProfileAuthorisationRecord.active.is_(True)
                )
            )
            .scalars()
            .all()
        )

    def save_decision(self, decision: GovernorDecision) -> GovernorDecisionRecord:
        rec = GovernorDecisionRecord(
            id=decision.decision_id,
            evaluated_at=decision.evaluated_at,
            previous_mode=decision.previous_mode,
            desired_mode=decision.desired_mode,
            current_active_profile=decision.current_active_profile,
            requested_profile=decision.requested_profile,
            decision_reason=decision.decision_reason,
            deployment_required=decision.deployment_required,
            deployment_authorised=decision.deployment_authorised,
            decision_json=decision.model_dump(mode="json"),
        )
        self._session.add(rec)
        self._session.flush()
        return rec

    def list_decisions(self, limit: int = 50, offset: int = 0) -> list[GovernorDecisionRecord]:
        return list(
            self._session.execute(
                select(GovernorDecisionRecord)
                .order_by(GovernorDecisionRecord.evaluated_at.desc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )

    def get_pending_transition(self) -> GovernorTransitionRecord | None:
        return self._session.execute(
            select(GovernorTransitionRecord)
            .where(GovernorTransitionRecord.status.in_(["pending_execution", "executing"]))
            .order_by(GovernorTransitionRecord.requested_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def create_transition(
        self,
        *,
        decision_id: str,
        from_profile: str,
        to_profile: str,
        from_mode: str,
        to_mode: str,
        policy_id: str | None,
        policy_version: int | None,
        deployment_id: str | None,
        target_config_hash: str | None,
        status: str,
        trigger_reason: str,
    ) -> GovernorTransitionRecord:
        rec = GovernorTransitionRecord(
            id=str(uuid.uuid4()),
            decision_id=decision_id,
            from_profile=from_profile,
            to_profile=to_profile,
            from_mode=from_mode,
            to_mode=to_mode,
            policy_id=policy_id,
            policy_version=policy_version,
            deployment_id=deployment_id,
            target_config_hash=target_config_hash,
            status=status,
            trigger_reason=trigger_reason,
        )
        self._session.add(rec)
        self._session.flush()
        return rec

    def get_transition(self, transition_id: str) -> GovernorTransitionRecord | None:
        return self._session.get(GovernorTransitionRecord, transition_id)

    def list_transitions(self, limit: int = 50, offset: int = 0) -> list[GovernorTransitionRecord]:
        return list(
            self._session.execute(
                select(GovernorTransitionRecord)
                .order_by(GovernorTransitionRecord.requested_at.desc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )

    def get_active_override(self, now: datetime) -> GovernorManualOverrideRecord | None:
        rec = self._session.execute(
            select(GovernorManualOverrideRecord)
            .where(GovernorManualOverrideRecord.active.is_(True))
            .order_by(GovernorManualOverrideRecord.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if rec is None:
            return None
        exp = (
            rec.expires_at.replace(tzinfo=UTC)
            if rec.expires_at.tzinfo is None
            else rec.expires_at.astimezone(UTC)
        )
        now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
        if now_utc > exp:
            rec.active = False
            rec.released_at = now_utc
            self._session.flush()
            return None
        return rec

    def set_override(
        self,
        *,
        target_profile: str,
        actor: str,
        reason: str,
        expires_at: datetime,
    ) -> GovernorManualOverrideRecord:
        existing = (
            self._session.execute(
                select(GovernorManualOverrideRecord).where(
                    GovernorManualOverrideRecord.active.is_(True)
                )
            )
            .scalars()
            .all()
        )
        for row in existing:
            row.active = False
            row.released_at = _utc_now()
        rec = GovernorManualOverrideRecord(
            id=str(uuid.uuid4()),
            target_profile=target_profile,
            actor=actor,
            reason=reason,
            active=True,
            expires_at=expires_at,
        )
        self._session.add(rec)
        self._session.flush()
        return rec

    def release_override(self) -> int:
        rows = list(
            self._session.execute(
                select(GovernorManualOverrideRecord).where(
                    GovernorManualOverrideRecord.active.is_(True)
                )
            )
            .scalars()
            .all()
        )
        now = _utc_now()
        for row in rows:
            row.active = False
            row.released_at = now
        self._session.flush()
        return len(rows)

    def record_budget_exception(
        self,
        *,
        decision_id: str,
        health_state: str,
        monthly_budget_usd: str,
        projected_monthly_cost_usd: str,
        overrun_usd: str,
        reason: str,
    ) -> GovernorBudgetExceptionRecord:
        rec = GovernorBudgetExceptionRecord(
            id=str(uuid.uuid4()),
            decision_id=decision_id,
            health_state=health_state,
            monthly_budget_usd=monthly_budget_usd,
            projected_monthly_cost_usd=projected_monthly_cost_usd,
            overrun_usd=overrun_usd,
            reason=reason,
        )
        self._session.add(rec)
        self._session.flush()
        return rec
