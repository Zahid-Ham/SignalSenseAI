"""Hysteresis-aware sustained recovery detector."""

from __future__ import annotations

from app.intelligence.anomaly_detection.models import ServiceHealthObservation
from app.intelligence.anomaly_detection.thresholds import IncidentDetectionThresholds


class RecoveryDetector:
    """Evaluates whether an observation qualifies as a valid healthy recovery sample."""

    def __init__(self, thresholds: IncidentDetectionThresholds) -> None:
        self._t = thresholds

    def is_healthy_recovery_sample(self, obs: ServiceHealthObservation) -> tuple[bool, str]:
        """Return (is_healthy, reason); missing/insufficient telemetry never counts as healthy."""
        if obs.completeness in {"unavailable", "insufficient"} or obs.request_count is None:
            return False, "Telemetry unavailable or insufficient; cannot count toward recovery."
        if obs.request_count < self._t.min_request_count:
            return (
                False,
                f"Request count ({obs.request_count:.1f}) below min_request_count "
                f"({self._t.min_request_count}).",
            )
        if obs.technical_error_rate is None:
            return False, "Technical error rate unavailable."
        if obs.technical_error_rate > self._t.recovery_error_rate:
            return (
                False,
                f"Technical error rate ({obs.technical_error_rate:.2%}) above recovery threshold "
                f"({self._t.recovery_error_rate:.2%}).",
            )
        if (
            obs.p95_latency_ms is not None
            and (obs.histogram_observations or 0.0) >= self._t.min_histogram_observations
            and obs.p95_latency_ms > self._t.recovery_p95_latency_ms
        ):
            return (
                False,
                f"P95 latency ({obs.p95_latency_ms:.1f} ms) above recovery threshold "
                f"({self._t.recovery_p95_latency_ms:.1f} ms).",
            )
        return True, "Error rate and latency within sustained recovery thresholds."
