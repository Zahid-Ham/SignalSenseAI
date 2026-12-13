"""APScheduler wrapper for optional periodic incident evaluation."""

from __future__ import annotations

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.core.logging import get_logger
from app.workers.incident_worker import IncidentWorker

logger = get_logger("workers.scheduler")


class IncidentScheduler:
    """Manages periodic incident evaluation inside a single scheduler-owning backend process."""

    def __init__(self, *, worker: IncidentWorker, interval_seconds: int) -> None:
        self._worker = worker
        self._interval_seconds = interval_seconds
        self._scheduler = AsyncIOScheduler(timezone="UTC")
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        self._scheduler.add_job(
            self._worker.run_once,
            "interval",
            seconds=self._interval_seconds,
            id="incident_evaluation",
            max_instances=1,
            coalesce=True,
        )
        self._scheduler.start()
        self._started = True
        logger.info("incident_scheduler_started interval_seconds=%d", self._interval_seconds)

    def shutdown(self) -> None:
        if self._started:
            self._scheduler.shutdown(wait=False)
            self._started = False
            logger.info("incident_scheduler_stopped")
