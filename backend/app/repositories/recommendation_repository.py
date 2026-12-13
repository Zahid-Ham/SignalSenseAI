"""Repository for recommendation generation runs, recommendations, and audit events."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.recommendation import (
    RecommendationRecord,
    RecommendationReviewEventRecord,
    RecommendationRunRecord,
)


class RecommendationRepository:
    """Synchronous SQLAlchemy data access for recommendations."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_run(self, rec: RecommendationRunRecord) -> RecommendationRunRecord:
        self._session.add(rec)
        self._session.flush()
        return rec

    def get_run(self, run_id: str) -> RecommendationRunRecord | None:
        return self._session.get(RecommendationRunRecord, run_id)

    def get_latest_run(self) -> RecommendationRunRecord | None:
        stmt = select(RecommendationRunRecord).order_by(RecommendationRunRecord.created_at.desc())
        return self._session.execute(stmt).scalars().first()

    def list_runs(
        self, *, limit: int = 20, offset: int = 0
    ) -> tuple[list[RecommendationRunRecord], int]:
        total = int(
            self._session.execute(
                select(func.count()).select_from(RecommendationRunRecord)
            ).scalar_one()
        )
        rows = list(
            self._session.execute(
                select(RecommendationRunRecord)
                .order_by(RecommendationRunRecord.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).scalars()
        )
        return rows, total

    def get_active_by_fingerprint(self, fingerprint: str) -> RecommendationRecord | None:
        stmt = (
            select(RecommendationRecord)
            .where(
                RecommendationRecord.fingerprint == fingerprint,
                RecommendationRecord.review_status.in_(["open", "under_review"]),
            )
            .order_by(RecommendationRecord.created_at.desc())
        )
        return self._session.execute(stmt).scalars().first()

    def create_recommendation(self, rec: RecommendationRecord) -> RecommendationRecord:
        self._session.add(rec)
        self._session.flush()
        return rec

    def add_event(self, ev: RecommendationReviewEventRecord) -> RecommendationReviewEventRecord:
        self._session.add(ev)
        self._session.flush()
        return ev

    def get_recommendation(self, recommendation_id: str) -> RecommendationRecord | None:
        return self._session.get(RecommendationRecord, recommendation_id)

    def get_history(self, recommendation_id: str) -> list[RecommendationReviewEventRecord]:
        stmt = (
            select(RecommendationReviewEventRecord)
            .where(RecommendationReviewEventRecord.recommendation_id == recommendation_id)
            .order_by(RecommendationReviewEventRecord.occurred_at.asc())
        )
        return list(self._session.execute(stmt).scalars())

    def list_recommendations(
        self,
        *,
        service_id: str | None = None,
        signal_type: str | None = None,
        category: str | None = None,
        diagnostic_risk: str | None = None,
        priority_tier: str | None = None,
        review_status: str | None = None,
        eligibility_status: str | None = None,
        analysis_run_id: str | None = None,
        generation_run_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RecommendationRecord], int]:
        stmt = select(RecommendationRecord)
        count_stmt = select(func.count()).select_from(RecommendationRecord)

        filters = []
        if service_id:
            filters.append(RecommendationRecord.service_id == service_id)
        if signal_type:
            filters.append(RecommendationRecord.signal_type == signal_type)
        if category:
            filters.append(RecommendationRecord.category == category)
        if diagnostic_risk:
            filters.append(RecommendationRecord.diagnostic_risk == diagnostic_risk)
        if priority_tier:
            filters.append(RecommendationRecord.priority_tier == priority_tier)
        if review_status:
            filters.append(RecommendationRecord.review_status == review_status)
        if eligibility_status:
            filters.append(RecommendationRecord.eligibility_status == eligibility_status)
        if analysis_run_id:
            filters.append(RecommendationRecord.analysis_run_id == analysis_run_id)
        if generation_run_id:
            filters.append(RecommendationRecord.generation_run_id == generation_run_id)

        for cond in filters:
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(
                    RecommendationRecord.priority_score.desc(),
                    RecommendationRecord.created_at.desc(),
                )
                .limit(limit)
                .offset(offset)
            ).scalars()
        )
        return rows, total
