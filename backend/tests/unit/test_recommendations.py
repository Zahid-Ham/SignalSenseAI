"""Unit tests for recommendation generation, protection, eligibility, ranking, and explanations."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.intelligence.anomaly_detection.models import GovernorHealthContract
from app.intelligence.cost_estimation.cost_estimator import CostEstimator
from app.intelligence.cost_estimation.models import VolumeEstimateBundle
from app.intelligence.cost_estimation.pricing_engine import PricingProfileSpec
from app.intelligence.recommendations.models import ProposedActionSpec
from app.intelligence.recommendations.recommendation_engine import RecommendationEngine
from app.intelligence.recommendations.thresholds import RecommendationThresholds
from pydantic import ValidationError


def _sample_findings() -> list[dict]:
    return [
        {
            "id": "f-log-noise",
            "signal_type": "logs",
            "finding_category": "explicit_demo_noise_log",
            "service_id": "demo/api-gateway",
            "service_name": "api-gateway",
            "service_namespace": "demo",
            "target_identifier": "INFO:abc123",
            "title": "Repetitive INFO heartbeat log",
            "explanation": "Repeated 100 times in 500 sampled records.",
            "observed_measurements": {
                "group_occurrences_in_sample": 100,
                "share_of_inspected_logs": 0.2,
            },
            "supporting_evidence": {
                "template_id": "abc123",
                "severity": "INFO",
                "normalised_template": "demo_noise_repetitive_log",
            },
            "measurement_completeness": "sampled",
            "confidence": "high",
            "protection_status": "eligible_for_review",
            "potential_optimisation": "Filter routine heartbeat logs.",
        },
        {
            "id": "f-trace-healthy",
            "signal_type": "traces",
            "finding_category": "repetitive_healthy_trace_group",
            "service_id": "demo/api-gateway",
            "service_name": "api-gateway",
            "service_namespace": "demo",
            "target_identifier": "POST /checkout#fp1",
            "title": "Repetitive healthy checkout traces",
            "explanation": "20 of 25 inspected traces share healthy structure.",
            "observed_measurements": {"group_trace_count": 20, "share_of_inspected_traces": 0.8},
            "supporting_evidence": {"fingerprint": "fp1"},
            "measurement_completeness": "sampled",
            "confidence": "high",
            "protection_status": "eligible_for_review",
            "potential_optimisation": "Tail-sample healthy traces.",
        },
        {
            "id": "f-metric-le",
            "signal_type": "metrics",
            "finding_category": "protected_high_cardinality_dimension",
            "service_id": "demo/api-gateway",
            "service_name": "api-gateway",
            "service_namespace": "demo",
            "target_identifier": "demo_http_request_duration_ms_milliseconds_bucket{le}",
            "title": "Protected histogram bucket label",
            "explanation": "Histogram le label.",
            "observed_measurements": {
                "observed_series_count": 32,
                "potential_series_reduction": 30,
            },
            "supporting_evidence": {
                "metric_name": "demo_http_request_duration_ms_milliseconds_bucket",
                "candidate_label": "le",
            },
            "measurement_completeness": "complete",
            "confidence": "high",
            "protection_status": "protected",
            "protection_reasons": [
                "Histogram bucket boundary label 'le' is structurally required."
            ],
        },
        {
            "id": "f-unknown",
            "signal_type": "logs",
            "finding_category": "repetitive_low_value_log_pattern",
            "service_id": "demo/api-gateway",
            "service_name": "api-gateway",
            "service_namespace": "demo",
            "target_identifier": "UNKNOWN:xyz",
            "title": "Unknown severity log",
            "explanation": "Unknown severity.",
            "observed_measurements": {
                "group_occurrences_in_sample": 50,
                "share_of_inspected_logs": 0.1,
            },
            "supporting_evidence": {"template_id": "xyz", "severity": "UNKNOWN"},
            "measurement_completeness": "sampled",
            "confidence": "low",
            "protection_status": "unknown_eligibility",
        },
    ]


def test_recommendation_engine_healthy_vs_incident_and_protection() -> None:
    now = datetime.now(UTC)
    pricing = PricingProfileSpec()
    volumes = VolumeEstimateBundle(
        window_start=now - timedelta(minutes=15),
        window_end=now,
        observation_seconds=Decimal("900"),
        metrics_available=True,
        logs_available=True,
        traces_available=True,
        active_series_total=50,
        active_series_by_service={"demo/api-gateway": 50},
        log_records_observed=Decimal("500"),
        log_records_by_service={"demo/api-gateway": Decimal("500")},
        log_estimated_bytes_observed=Decimal("100000"),
        accepted_spans_observed=Decimal("1000"),
        spans_by_service={"demo/api-gateway": Decimal("1000")},
        trace_estimated_bytes_observed=Decimal("512000"),
    )
    cost_snap = CostEstimator().estimate_costs(
        volumes=volumes, pricing=pricing, pricing_profile_id="p1"
    )

    engine = RecommendationEngine(RecommendationThresholds())
    healthy_contract = GovernorHealthContract(
        global_health_state="healthy",
        service_health_states={"demo/api-gateway": "healthy"},
        active_incident_count=0,
    )
    recs = engine.generate(
        now=now,
        analysis_run_id="arun-1",
        analysis_completed_at=now - timedelta(minutes=2),
        findings=_sample_findings(),
        cost_snapshot=cost_snap,
        cost_snapshot_id="cs-1",
        pricing=pricing,
        pricing_snapshot_id="ps-1",
        cost_created_at=now - timedelta(minutes=2),
        health_contract=healthy_contract,
        health_evaluation_id="he-1",
        health_evaluated_at=now - timedelta(minutes=1),
    )
    assert len(recs) == 4
    by_cat = {r.category: r for r in recs}

    # Eligible items when healthy
    assert by_cat["repetitive_noise_log_reduction"].eligibility_status == "eligible_for_review"
    assert by_cat["healthy_trace_tail_sampling"].eligibility_status == "eligible_for_review"
    assert by_cat["healthy_trace_tail_sampling"].estimated_financial_impact["available"] is True

    # Protected & unknown items are blocked_diagnostic_protection with unacceptable risk
    assert (
        by_cat["protected_metric_dimension"].eligibility_status == "blocked_diagnostic_protection"
    )
    assert by_cat["protected_metric_dimension"].diagnostic_risk == "unacceptable"
    assert by_cat["protected_metric_dimension"].estimated_financial_impact["available"] is False
    assert (
        by_cat["repetitive_informational_log_reduction"].eligibility_status
        == "blocked_diagnostic_protection"
    )

    # Active incident blocks eligible recommendations
    inc_contract = GovernorHealthContract(
        global_health_state="incident",
        service_health_states={"demo/api-gateway": "incident"},
        active_incident_count=1,
    )
    recs_inc = engine.generate(
        now=now,
        analysis_run_id="arun-1",
        analysis_completed_at=now - timedelta(minutes=2),
        findings=_sample_findings(),
        cost_snapshot=cost_snap,
        cost_snapshot_id="cs-1",
        pricing=pricing,
        pricing_snapshot_id="ps-1",
        cost_created_at=now - timedelta(minutes=2),
        health_contract=inc_contract,
        health_evaluation_id="he-2",
        health_evaluated_at=now - timedelta(minutes=1),
    )
    assert all(
        r.eligibility_status in {"blocked_active_incident", "blocked_diagnostic_protection"}
        for r in recs_inc
    )

    # Unknown or stale health cannot authorise optimisation
    unk_contract = GovernorHealthContract(global_health_state="unknown", service_health_states={})
    recs_unk = engine.generate(
        now=now,
        analysis_run_id="arun-1",
        analysis_completed_at=now - timedelta(minutes=2),
        findings=_sample_findings()[:1],
        cost_snapshot=None,
        cost_snapshot_id=None,
        pricing=None,
        pricing_snapshot_id=None,
        cost_created_at=None,
        health_contract=unk_contract,
        health_evaluation_id=None,
        health_evaluated_at=None,
    )
    assert recs_unk[0].eligibility_status == "blocked_insufficient_health"
    assert recs_unk[0].estimated_financial_impact["available"] is False


def test_proposed_action_rejects_arbitrary_action_type() -> None:
    with pytest.raises(ValidationError):
        ProposedActionSpec(
            action_type="run_shell_command",  # type: ignore[arg-type]
            target_signal="logs",
            target_service="demo/gw",
            target_identifier="x",
        )


def test_eligibility_recovering_deferral_and_stale_freshness() -> None:
    from app.intelligence.recommendations.eligibility_evaluator import EligibilityEvaluator

    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    ev = EligibilityEvaluator(RecommendationThresholds())

    # Recovering state defers optimisation
    status_rec, _, _ = ev.evaluate(
        now=now,
        analysis_completed_at=now - timedelta(minutes=2),
        cost_created_at=now - timedelta(minutes=2),
        health_evaluated_at=now - timedelta(minutes=1),
        service_health_state="recovering",
        global_health_state="recovering",
        active_incident_count=0,
        is_hard_protected=False,
        protection_reasons=[],
        diagnostic_risk="low",
        requires_source_code_change=False,
    )
    assert status_rec == "deferred_recovering"

    # Stale analysis triggers stale status
    status_stale, _, freshness_stale = ev.evaluate(
        now=now,
        analysis_completed_at=now - timedelta(minutes=90),
        cost_created_at=now - timedelta(minutes=2),
        health_evaluated_at=now - timedelta(minutes=1),
        service_health_state="healthy",
        global_health_state="healthy",
        active_incident_count=0,
        is_hard_protected=False,
        protection_reasons=[],
        diagnostic_risk="low",
        requires_source_code_change=False,
    )
    assert status_stale == "stale"
    assert freshness_stale["analysis_stale"] is True

    # Stale health triggers blocked_insufficient_health
    status_h_stale, _, freshness_h_stale = ev.evaluate(
        now=now,
        analysis_completed_at=now - timedelta(minutes=2),
        cost_created_at=now - timedelta(minutes=2),
        health_evaluated_at=now - timedelta(minutes=25),
        service_health_state="healthy",
        global_health_state="healthy",
        active_incident_count=0,
        is_hard_protected=False,
        protection_reasons=[],
        diagnostic_risk="low",
        requires_source_code_change=False,
    )
    assert status_h_stale == "blocked_insufficient_health"
    assert freshness_h_stale["health_stale"] is True
