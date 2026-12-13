"""Single-flight periodic incident-detection worker."""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.logging import get_logger
from app.services.incident_service import IncidentService

logger = get_logger("workers.incident")


class IncidentWorker:
    """Executes bounded incident evaluations and tracks worker health counters."""

    def __init__(self, incident_service: IncidentService) -> None:
        self._service = incident_service
        self.last_success_at: datetime | None = None
        self.last_failure_at: datetime | None = None
        self.failure_count: int = 0
        self.run_count: int = 0

    async def run_once(self) -> None:
        try:
            res = await self._service.evaluate_once()
            self.run_count += 1
            if res.status == "failed":
                self.last_failure_at = datetime.now(UTC)
                self.failure_count += 1
            else:
                self.last_success_at = datetime.now(UTC)
            logger.info(
                "incident_evaluation_complete status=%s services=%d created=%d resolved=%d",
                res.status,
                res.services_evaluated,
                res.incidents_created,
                res.incidents_resolved,
            )
        except Exception as exc:
            self.last_failure_at = datetime.now(UTC)
            self.failure_count += 1
            logger.warning("incident_evaluation_error error=%s", type(exc).__name__)
