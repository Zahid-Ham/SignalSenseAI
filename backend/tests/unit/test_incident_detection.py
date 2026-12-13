"""Unit tests for baselines, thresholds, anomalies, classification, state machine, correlation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from app.intelligence.anomaly_detection.anomaly_detector import AnomalyDetector
from app.intelligence.anomaly_detection.baseline_detector import BaselineDetector
from app.intelligence.anomaly_detection.incident_classifier import classify_service_anomalies
from app.intelligence.anomaly_detection.incident_correlator import correlate_active_incidents
from app.intelligence.anomaly_detection.incident_state_machine import IncidentStateMachine
from app.intelligence.anomaly_detection.models import ServiceHealthObservation
from app.intelligence.anomaly_detection.recovery_detector import RecoveryDetector
from app.intelligence.anomaly_detection.thresholds import IncidentDetectionThresholds


def _obs(
    *,
    svc: str = "payment-service",
    req_cnt: float | None = 50.0,
    req_rate: float | None = 1.0,
    err_rate: float | None = 0.0,
    p95_ms: float | None = 40.0,
    hist_cnt: float | None = 50.0,
    completeness: str = "complete",
) -> ServiceHealthObservation:
    now = datetime.now(UTC)
    return ServiceHealthObservation(
        service_id=f"demo/{svc}",
        service_name=svc,
        service_namespace="demo",
        window_start=now - timedelta(minutes=2),
        window_end=now,
        observed_at=now,
        request_count=req_cnt,
        request_rate=req_rate,
        technical_failure_count=(req_cnt * err_rate)
        if (req_cnt and err_rate is not None)
        else None,
        technical_error_rate=err_rate,
        p95_latency_ms=p95_ms,
        histogram_observations=hist_cnt,
        completeness=completeness,  # type: ignore[arg-type]
    )


def test_baseline_detector_states_and_zero_variance() -> None:
    t = IncidentDetectionThresholds(min_baseline_observations=4, mad_floor_latency_ms=25.0)
    bd = BaselineDetector(t)

    assert (
        bd.compute_baseline(
            service_id="demo/svc", metric_name="p95", historical_values=[], mad_floor=25.0
        ).state
        == "initialising"
    )

    assert (
        bd.compute_baseline(
            service_id="demo/svc", metric_name="p95", historical_values=[10.0, 12.0], mad_floor=25.0
        ).state
        == "insufficient_data"
    )

    # Zero variance uses configured MAD floor
    ready = bd.compute_baseline(
        service_id="demo/svc",
        metric_name="p95",
        historical_values=[50.0, 50.0, 50.0, 50.0],
        mad_floor=25.0,
        frozen_during_incident=True,
    )
    assert ready.state == "ready"
    assert ready.median == 50.0
    assert ready.mad == 25.0
    assert ready.frozen_during_incident is True


def test_healthy_traffic_spike_not_classified_as_incident() -> None:
    t = IncidentDetectionThresholds(min_baseline_observations=4, min_request_count=5)
    bd = BaselineDetector(t)
    ad = AnomalyDetector(t)

    b_rps = bd.compute_baseline(
        service_id="demo/api-gateway",
        metric_name="request_rate",
        historical_values=[1.0, 1.1, 0.9, 1.0],
        mad_floor=0.2,
    )
    b_lat = bd.compute_baseline(
        service_id="demo/api-gateway",
        metric_name="p95_latency_ms",
        historical_values=[40.0, 42.0, 38.0, 40.0],
        mad_floor=25.0,
    )

    spike_obs = _obs(svc="api-gateway", req_cnt=300.0, req_rate=5.0, err_rate=0.0, p95_ms=45.0)
    anomalies = ad.evaluate(
        obs=spike_obs, baselines={"request_rate": b_rps, "p95_latency_ms": b_lat}
    )
    assert any(
        a.metric_name == "request_rate" and not a.is_technical_incident_signal for a in anomalies
    )
    assert classify_service_anomalies(obs=spike_obs, anomalies=anomalies) is None


def test_error_latency_and_missing_telemetry_classification() -> None:
    t = IncidentDetectionThresholds(min_request_count=5, min_histogram_observations=5)
    ad = AnomalyDetector(t)

    # Unavailable telemetry -> availability anomaly, NOT healthy, NOT technical incident
    unavail = _obs(req_cnt=None, err_rate=None, p95_ms=None, completeness="unavailable")
    anoms_u = ad.evaluate(obs=unavail, baselines={})
    assert anoms_u[0].metric_name == "telemetry_availability"
    assert classify_service_anomalies(obs=unavail, anomalies=anoms_u) is None

    # Combined critical error + slow latency
    comb = _obs(req_cnt=40.0, err_rate=0.25, p95_ms=1200.0, hist_cnt=40.0)
    anoms_c = ad.evaluate(obs=comb, baselines={})
    cls = classify_service_anomalies(obs=comb, anomalies=anoms_c)
    assert cls is not None
    assert cls["category"] == "combined_error_and_latency_incident"
    assert cls["severity"] == "critical"


def test_state_machine_hysteresis_recovery_and_correlation() -> None:
    t = IncidentDetectionThresholds(
        min_consecutive_abnormal_for_incident=2,
        min_consecutive_healthy_for_recovery=2,
        recovery_hold_seconds=30,
    )
    sm = IncidentStateMachine(t)
    rec = RecoveryDetector(t)

    with pytest.raises(ValueError):
        sm.validate_transition("resolved", "active")

    # Missing telemetry cannot advance recovery
    ok_missing, _ = rec.is_healthy_recovery_sample(_obs(req_cnt=2.0, completeness="insufficient"))
    assert ok_missing is False

    # Sustained recovery requires hold duration + consecutive healthy
    t0 = datetime.now(UTC)
    s1, _ = sm.evaluate_healthy_observation(
        current_state="active", consecutive_healthy=0, recovery_started_at=None, now=t0
    )
    assert s1 == "recovering"
    s2, _ = sm.evaluate_healthy_observation(
        current_state="recovering",
        consecutive_healthy=1,
        recovery_started_at=t0,
        now=t0 + timedelta(seconds=35),
    )
    assert s2 == "resolved"

    # Multi-service correlation
    corrs = correlate_active_incidents(
        [
            {"id": "1", "service_id": "demo/api-gateway", "service_name": "api-gateway"},
            {"id": "2", "service_id": "demo/order-service", "service_name": "order-service"},
            {"id": "3", "service_id": "demo/payment-service", "service_name": "payment-service"},
        ]
    )
    assert len(corrs) == 1
    assert corrs[0]["suspected_originating_service"] == "demo/payment-service"

    # Recovery interrupted if abnormal observation returns during recovering
    s_back, _ = sm.evaluate_abnormal_observation(
        current_state="recovering",
        consecutive_abnormal=0,
        incoming_severity="warning",
        sample_count=20.0,
    )
    assert s_back == "active"

    # Unavailable telemetry cannot count as healthy recovery sample
    ok_unavail, _ = rec.is_healthy_recovery_sample(
        _obs(req_cnt=None, err_rate=None, p95_ms=None, completeness="unavailable")
    )
    assert ok_unavail is False
