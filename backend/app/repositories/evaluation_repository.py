"""Repository for persisted Before-and-After Evaluation experiments (Command 15)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.evaluation import EvaluationRecord


class EvaluationRepository:
    """Data-access layer for EvaluationRecord."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, rec: EvaluationRecord) -> EvaluationRecord:
        self._session.add(rec)
        self._session.flush()
        return rec

    def get(self, evaluation_id: str) -> EvaluationRecord | None:
        return self._session.get(EvaluationRecord, evaluation_id)

    def get_latest_completed(self) -> EvaluationRecord | None:
        return self._session.execute(
            select(EvaluationRecord)
            .where(EvaluationRecord.status.in_(["completed", "completed_with_limitations"]))
            .order_by(EvaluationRecord.completed_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def list_evaluations(
        self,
        *,
        experiment_type: str | None = None,
        status: str | None = None,
        scenario_name: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[EvaluationRecord], int]:
        stmt = select(EvaluationRecord)
        count_stmt = select(func.count()).select_from(EvaluationRecord)
        if experiment_type:
            stmt = stmt.where(EvaluationRecord.experiment_type == experiment_type)
            count_stmt = count_stmt.where(EvaluationRecord.experiment_type == experiment_type)
        if status:
            stmt = stmt.where(EvaluationRecord.status == status)
            count_stmt = count_stmt.where(EvaluationRecord.status == status)
        if scenario_name:
            stmt = stmt.where(EvaluationRecord.scenario_name == scenario_name)
            count_stmt = count_stmt.where(EvaluationRecord.scenario_name == scenario_name)
        total = int(self._session.execute(count_stmt).scalar_one())
        rows = list(
            self._session.execute(
                stmt.order_by(EvaluationRecord.created_at.desc()).limit(limit).offset(offset)
            )
            .scalars()
            .all()
        )
        return rows, total

    def get_summary_counts(self) -> dict[str, int]:
        rows = list(self._session.execute(select(EvaluationRecord)).scalars().all())
        return {
            "total_evaluations": len(rows),
            "completed_evaluations": sum(
                1 for r in rows if r.status in {"completed", "completed_with_limitations"}
            ),
            "pending_evaluations": sum(
                1 for r in rows if r.status in {"draft", "pending", "running", "collecting_results"}
            ),
            "failed_or_inconclusive": sum(
                1 for r in rows if r.status in {"failed", "inconclusive", "cancelled"}
            ),
        }
