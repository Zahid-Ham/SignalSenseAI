"""Single-flight periodic scheduler and worker for the Budget Governor (Command 14)."""

from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler

from app.core.logging import get_logger
from app.services.governor_service import GovernorService

logger = get_logger("governor_worker")


class GovernorWorker:
    """Single-flight wrapper executing periodic Budget Governor evaluations."""

    def __init__(self, service: GovernorService) -> None:
        self._service = service

    def run_once(self) -> None:
        try:
            self._service.evaluate(execute_if_authorised=True)
        except RuntimeError as exc:
            logger.info("governor_worker_skipped reason=%s", exc)
        except Exception as exc:
            logger.warning("governor_worker_error error=%s", exc)


class GovernorScheduler:
    """Optional APScheduler wrapper (disabled by default via governor_scheduler_enabled=False)."""

    def __init__(self, worker: GovernorWorker, interval_seconds: int = 30) -> None:
        self._worker = worker
        self._interval = interval_seconds
        self._scheduler: BackgroundScheduler | None = None

    def start(self) -> None:
        if self._scheduler is not None:
            return
        sched = BackgroundScheduler(timezone="UTC")
        sched.add_job(
            self._worker.run_once,
            trigger="interval",
            seconds=self._interval,
            max_instances=1,
            coalesce=True,
            id="budget_governor_evaluation",
        )
        sched.start()
        self._scheduler = sched
        logger.info("governor_scheduler_started interval_seconds=%s", self._interval)

    def shutdown(self) -> None:
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None
            logger.info("governor_scheduler_stopped")
