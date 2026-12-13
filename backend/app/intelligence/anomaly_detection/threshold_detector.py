"""Absolute threshold detector with minimum sample and telemetry freshness safeguards."""

from __future__ import annotations

from app.intelligence.anomaly_detection.models import AnomalyEvidence, ServiceHealthObservation
from app.intelligence.anomaly_detection.thresholds import IncidentDetectionThresholds


class ThresholdDetector:
    """Evaluates service-health observations against configured absolute thresholds."""

    def __init__(self, thresholds: IncidentDetectionThresholds) -> None:
        self._t = thresholds

    def evaluate(self, obs: ServiceHealthObservation) -> list[AnomalyEvidence]:
        anomalies: list[AnomalyEvidence] = []

        if obs.completeness == "unavailable" or obs.request_count is None:
            anomalies.append(
                AnomalyEvidence(
                    service_id=obs.service_id,
                    metric_name="telemetry_availability",
                    current_value=None,
                    threshold_exceeded="primary_health_metrics_unavailable",
                    window_start=obs.window_start,
                    window_end=obs.window_end,
                    sample_count=None,
                    severity="warning",
                    confidence="low",
                    detection_method="availability",
                    is_technical_incident_signal=False,
                    explanation=f"Primary request metrics unavailable for '{obs.service_id}'.",
                    warnings=obs.warnings,
                )
            )
            return anomalies

        if (
            obs.data_freshness_seconds is not None
            and obs.data_freshness_seconds > self._t.max_telemetry_age_seconds
        ):
            anomalies.append(
                AnomalyEvidence(
                    service_id=obs.service_id,
                    metric_name="telemetry_freshness_seconds",
                    current_value=obs.data_freshness_seconds,
                    threshold_exceeded=f">{self._t.max_telemetry_age_seconds}s",
                    window_start=obs.window_start,
                    window_end=obs.window_end,
                    sample_count=obs.request_count,
                    severity="warning",
                    confidence="low",
                    detection_method="availability",
                    is_technical_incident_signal=False,
                    explanation=(
                        f"Telemetry for '{obs.service_id}' is stale "
                        f"({obs.data_freshness_seconds:.1f}s > "
                        f"{self._t.max_telemetry_age_seconds}s)."
                    ),
                )
            )

        # Technical error rate check (guarded by min_request_count)
        if obs.technical_error_rate is not None and obs.request_count >= self._t.min_request_count:
            if obs.technical_error_rate >= self._t.critical_error_rate:
                anomalies.append(
                    AnomalyEvidence(
                        service_id=obs.service_id,
                        metric_name="technical_error_rate",
                        current_value=obs.technical_error_rate,
                        threshold_exceeded=f">={self._t.critical_error_rate:.2%}",
                        window_start=obs.window_start,
                        window_end=obs.window_end,
                        sample_count=obs.request_count,
                        severity="critical",
                        confidence=obs.confidence,
                        detection_method="absolute_threshold",
                        is_technical_incident_signal=True,
                        explanation=(
                            f"Technical error rate on '{obs.service_id}' reached "
                            f"{obs.technical_error_rate:.2%} across {obs.request_count:.0f} "
                            f"requests (critical threshold {self._t.critical_error_rate:.2%})."
                        ),
                    )
                )
            elif obs.technical_error_rate >= self._t.warning_error_rate:
                anomalies.append(
                    AnomalyEvidence(
                        service_id=obs.service_id,
                        metric_name="technical_error_rate",
                        current_value=obs.technical_error_rate,
                        threshold_exceeded=f">={self._t.warning_error_rate:.2%}",
                        window_start=obs.window_start,
                        window_end=obs.window_end,
                        sample_count=obs.request_count,
                        severity="warning",
                        confidence=obs.confidence,
                        detection_method="absolute_threshold",
                        is_technical_incident_signal=True,
                        explanation=(
                            f"Technical error rate on '{obs.service_id}' reached "
                            f"{obs.technical_error_rate:.2%} across {obs.request_count:.0f} "
                            f"requests (warning threshold {self._t.warning_error_rate:.2%})."
                        ),
                    )
                )

        # Latency P95 check (guarded by min_histogram_observations)
        if (
            obs.p95_latency_ms is not None
            and (obs.histogram_observations or 0.0) >= self._t.min_histogram_observations
        ):
            if obs.p95_latency_ms >= self._t.critical_p95_latency_ms:
                anomalies.append(
                    AnomalyEvidence(
                        service_id=obs.service_id,
                        metric_name="p95_latency_ms",
                        current_value=obs.p95_latency_ms,
                        threshold_exceeded=f">={self._t.critical_p95_latency_ms:.1f}ms",
                        window_start=obs.window_start,
                        window_end=obs.window_end,
                        sample_count=obs.histogram_observations,
                        severity="critical",
                        confidence=obs.confidence,
                        detection_method="absolute_threshold",
                        is_technical_incident_signal=True,
                        explanation=(
                            f"P95 latency on '{obs.service_id}' reached "
                            f"{obs.p95_latency_ms:.1f} ms "
                            f"(critical threshold {self._t.critical_p95_latency_ms:.1f} ms)."
                        ),
                    )
                )
            elif obs.p95_latency_ms >= self._t.warning_p95_latency_ms:
                anomalies.append(
                    AnomalyEvidence(
                        service_id=obs.service_id,
                        metric_name="p95_latency_ms",
                        current_value=obs.p95_latency_ms,
                        threshold_exceeded=f">={self._t.warning_p95_latency_ms:.1f}ms",
                        window_start=obs.window_start,
                        window_end=obs.window_end,
                        sample_count=obs.histogram_observations,
                        severity="warning",
                        confidence=obs.confidence,
                        detection_method="absolute_threshold",
                        is_technical_incident_signal=True,
                        explanation=(
                            f"P95 latency on '{obs.service_id}' reached "
                            f"{obs.p95_latency_ms:.1f} ms "
                            f"(warning threshold {self._t.warning_p95_latency_ms:.1f} ms)."
                        ),
                    )
                )

        return anomalies
