"""Unified statistical and threshold anomaly detector."""

from __future__ import annotations

from app.intelligence.anomaly_detection.models import (
    AnomalyEvidence,
    BaselineStats,
    ServiceHealthObservation,
)
from app.intelligence.anomaly_detection.threshold_detector import ThresholdDetector
from app.intelligence.anomaly_detection.thresholds import IncidentDetectionThresholds


class AnomalyDetector:
    """Combines absolute threshold checks with rolling MAD baseline deviations."""

    def __init__(self, thresholds: IncidentDetectionThresholds) -> None:
        self._t = thresholds
        self._threshold_detector = ThresholdDetector(thresholds)

    def evaluate(
        self,
        *,
        obs: ServiceHealthObservation,
        baselines: dict[str, BaselineStats],
    ) -> list[AnomalyEvidence]:
        anomalies = self._threshold_detector.evaluate(obs)
        seen_metrics = {a.metric_name for a in anomalies}

        # Relative latency check against ready baseline
        lat_base = baselines.get("p95_latency_ms")
        if (
            "p95_latency_ms" not in seen_metrics
            and lat_base is not None
            and lat_base.state == "ready"
            and lat_base.median is not None
            and lat_base.mad is not None
            and obs.p95_latency_ms is not None
            and (obs.histogram_observations or 0.0) >= self._t.min_histogram_observations
        ):
            rel = obs.p95_latency_ms / max(1.0, lat_base.median)
            z = (obs.p95_latency_ms - lat_base.median) / lat_base.mad
            if rel >= self._t.relative_latency_increase_ratio and z >= 3.0:
                anomalies.append(
                    AnomalyEvidence(
                        service_id=obs.service_id,
                        metric_name="p95_latency_ms",
                        current_value=obs.p95_latency_ms,
                        baseline_value=lat_base.median,
                        expected_range=(
                            lat_base.expected_low or 0.0,
                            lat_base.expected_high or 0.0,
                        ),
                        absolute_deviation=round(obs.p95_latency_ms - lat_base.median, 3),
                        relative_deviation=round(rel, 3),
                        statistical_score=round(z, 3),
                        threshold_exceeded=f">={self._t.relative_latency_increase_ratio}x_baseline",
                        window_start=obs.window_start,
                        window_end=obs.window_end,
                        sample_count=obs.histogram_observations,
                        severity="warning",
                        confidence=obs.confidence,
                        detection_method="rolling_baseline",
                        is_technical_incident_signal=True,
                        explanation=(
                            f"P95 latency ({obs.p95_latency_ms:.1f} ms) is {rel:.2f}x baseline "
                            f"median ({lat_base.median:.1f} ms, MAD z={z:.2f})."
                        ),
                    )
                )

        # Traffic spike/drop check (contextual traffic anomaly; NOT an automatic technical incident)
        rps_base = baselines.get("request_rate")
        if (
            rps_base is not None
            and rps_base.state == "ready"
            and rps_base.median is not None
            and rps_base.mad is not None
            and obs.request_rate is not None
            and (obs.request_count or 0.0) >= self._t.min_request_count
        ):
            z_rps = (obs.request_rate - rps_base.median) / rps_base.mad
            rel_rps = obs.request_rate / max(0.01, rps_base.median)
            if (
                abs(z_rps) >= self._t.request_rate_zscore_threshold
                or rel_rps >= self._t.request_rate_relative_spike_ratio
            ):
                direction = "spike" if obs.request_rate >= rps_base.median else "drop"
                anomalies.append(
                    AnomalyEvidence(
                        service_id=obs.service_id,
                        metric_name="request_rate",
                        current_value=obs.request_rate,
                        baseline_value=rps_base.median,
                        expected_range=(
                            rps_base.expected_low or 0.0,
                            rps_base.expected_high or 0.0,
                        ),
                        absolute_deviation=round(obs.request_rate - rps_base.median, 4),
                        relative_deviation=round(rel_rps, 3),
                        statistical_score=round(z_rps, 3),
                        threshold_exceeded=f"traffic_{direction}",
                        window_start=obs.window_start,
                        window_end=obs.window_end,
                        sample_count=obs.request_count,
                        severity="informational",
                        confidence=obs.confidence,
                        detection_method="rolling_baseline",
                        is_technical_incident_signal=False,
                        explanation=(
                            f"Request rate {direction} on '{obs.service_id}': "
                            f"{obs.request_rate:.3f} rps vs baseline {rps_base.median:.3f} rps "
                            f"(z={z_rps:.2f}); error rate and latency evaluated separately."
                        ),
                    )
                )

        return anomalies
