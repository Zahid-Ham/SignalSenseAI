"""Robust rolling historical baseline engine using Median and MAD."""

from __future__ import annotations

import numpy as np

from app.intelligence.anomaly_detection.models import BaselineState, BaselineStats
from app.intelligence.anomaly_detection.thresholds import IncidentDetectionThresholds


class BaselineDetector:
    """Computes robust historical baselines while preventing incident contamination."""

    def __init__(self, thresholds: IncidentDetectionThresholds) -> None:
        self._t = thresholds

    def compute_baseline(
        self,
        *,
        service_id: str,
        metric_name: str,
        historical_values: list[float],
        mad_floor: float,
        frozen_during_incident: bool = False,
        stale: bool = False,
    ) -> BaselineStats:
        """Compute Median/MAD baseline; excludes current observation and handles zero variance."""
        clean = [float(v) for v in historical_values if v is not None and np.isfinite(v)]
        n = len(clean)

        if n == 0:
            return BaselineStats(
                service_id=service_id,
                metric_name=metric_name,
                state="initialising",
                sample_count=0,
                frozen_during_incident=frozen_during_incident,
            )

        if n < self._t.min_baseline_observations:
            return BaselineStats(
                service_id=service_id,
                metric_name=metric_name,
                state="insufficient_data",
                sample_count=n,
                frozen_during_incident=frozen_during_incident,
            )

        arr = np.asarray(clean, dtype=np.float64)
        med = float(np.median(arr))
        mad_raw = float(np.median(np.abs(arr - med)))
        # Scale MAD to normal-consistent sigma (1.4826), bounded below by configured floor
        eff_mad = max(mad_floor, mad_raw * 1.4826)
        mean_val = float(np.mean(arr))
        std_val = float(np.std(arr))
        p95_val = float(np.percentile(arr, 95))

        expected_low = max(0.0, med - self._t.request_rate_zscore_threshold * eff_mad)
        expected_high = med + self._t.request_rate_zscore_threshold * eff_mad

        state: BaselineState = "stale" if stale else "ready"
        return BaselineStats(
            service_id=service_id,
            metric_name=metric_name,
            state=state,
            sample_count=n,
            median=round(med, 6),
            mad=round(eff_mad, 6),
            mean=round(mean_val, 6),
            std=round(std_val, 6),
            p95=round(p95_val, 6),
            expected_low=round(expected_low, 6),
            expected_high=round(expected_high, 6),
            frozen_during_incident=frozen_during_incident,
        )
