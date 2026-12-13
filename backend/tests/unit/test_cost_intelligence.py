"""Unit tests for financial units, pricing, volume, cost, attribution, and savings engines."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient
from app.integrations.tempo_client import TempoClient
from app.intelligence.cost_estimation.cost_estimator import CostEstimator
from app.intelligence.cost_estimation.models import VolumeEstimateBundle
from app.intelligence.cost_estimation.pricing_engine import PricingProfileSpec
from app.intelligence.cost_estimation.savings_estimator import SavingsEstimator
from app.intelligence.cost_estimation.units import (
    bytes_to_binary_gib,
    bytes_to_decimal_gb,
    count_to_millions,
    project_quantity,
    require_fraction,
    require_non_negative,
    round_money,
    validate_currency_code,
)
from app.intelligence.cost_estimation.volume_estimator import VolumeEstimator


def test_units_and_decimal_validation() -> None:
    assert bytes_to_decimal_gb(1_000_000_000) == Decimal("1")
    assert bytes_to_binary_gib(1_073_741_824) == Decimal("1")
    assert bytes_to_decimal_gb(1_073_741_824) != Decimal("1")
    assert count_to_millions(2_500_000) == Decimal("2.5")
    assert round_money(Decimal("1.23456"), 4) == Decimal("1.2346")
    assert project_quantity(
        Decimal("100"), observation_seconds=Decimal("3600"), projection_seconds=Decimal("86400")
    ) == Decimal("2400")
    assert validate_currency_code("eur") == "EUR"

    with pytest.raises(ValueError):
        require_non_negative(-1)
    with pytest.raises(ValueError):
        require_non_negative(float("nan"))
    with pytest.raises(ValueError):
        require_fraction("1.2")
    with pytest.raises(ValueError):
        validate_currency_code("US1")


def test_cost_estimator_independent_calculation_and_attribution() -> None:
    now = datetime.now(UTC)
    start = now - timedelta(hours=1)
    pricing = PricingProfileSpec(
        currency="USD",
        billing_month_days=30,
        metric_billing_model="active_series",
        metric_price_per_active_series_month=Decimal("0.2000"),
        metric_storage_enabled=False,
        log_billing_model="per_gb_ingested",
        log_price_per_gb_ingested=Decimal("0.5000"),
        log_storage_enabled=False,
        trace_billing_model="per_million_spans",
        trace_price_per_million_spans=Decimal("1.0000"),
        trace_storage_enabled=False,
    )
    # 1 hour = 3600s; 30 days = 720 hours
    volumes = VolumeEstimateBundle(
        window_start=start,
        window_end=now,
        observation_seconds=Decimal("3600"),
        metrics_available=True,
        logs_available=True,
        traces_available=True,
        active_series_total=100,
        active_series_by_service={"ns/gw": 60, "ns/ord": 40},
        log_records_observed=Decimal("1000"),
        log_records_by_service={"ns/gw": Decimal("500"), "ns/ord": Decimal("500")},
        # 1,000,000 bytes/hour -> 720,000,000 bytes/month = 0.72 GB * $0.50 = $0.3600
        log_estimated_bytes_observed=Decimal("1000000"),
        accepted_spans_observed=Decimal("10000"),
        # 10,000 spans/hour -> 7,200,000 spans/month = 7.2M * $1.00 = $7.2000
        spans_by_service={"ns/gw": Decimal("5000"), "ns/ord": Decimal("5000")},
    )
    snap = CostEstimator().estimate_costs(
        volumes=volumes, pricing=pricing, pricing_profile_id="prof-1"
    )
    assert snap.completeness == "complete"
    # Expected: Metrics = 100 * 0.20 = 20.0000; Logs = 0.3600; Traces = 7.2000; Total = 27.5600
    assert snap.monthly_total_cost == Decimal("27.5600")
    assert snap.signal_breakdown["metrics"]["monthly_cost"] == "20.0000"
    assert snap.signal_breakdown["logs"]["monthly_cost"] == "0.3600"
    assert snap.signal_breakdown["traces"]["monthly_cost"] == "7.2000"

    attr_sum = sum(
        (a.total_attributable_monthly_cost for a in snap.service_attributions), Decimal("0")
    )
    assert attr_sum + snap.unattributed_monthly_cost == snap.monthly_total_cost


def test_savings_estimator_protects_findings_and_deduplicates_overlap() -> None:
    now = datetime.now(UTC)
    pricing = PricingProfileSpec(
        metric_billing_model="active_series",
        metric_price_per_active_series_month=Decimal("0.1500"),
        metric_storage_enabled=False,
        log_storage_enabled=False,
        trace_storage_enabled=False,
    )
    volumes = VolumeEstimateBundle(
        window_start=now - timedelta(hours=1),
        window_end=now,
        observation_seconds=Decimal("3600"),
        metrics_available=True,
        logs_available=True,
        traces_available=True,
        active_series_total=200,
        active_series_by_service={"ns/gw": 200},
        log_records_observed=Decimal("1000"),
        log_records_by_service={"ns/gw": Decimal("1000")},
        log_estimated_bytes_observed=Decimal("5000000"),
        accepted_spans_observed=Decimal("10000"),
        spans_by_service={"ns/gw": Decimal("10000")},
        trace_estimated_bytes_observed=Decimal("5000000"),
    )
    snap = CostEstimator().estimate_costs(volumes=volumes, pricing=pricing, pricing_profile_id="p1")

    findings = [
        # Two overlapping labels on the SAME metric -> max reduction should be 100, NOT 180
        {
            "id": "f1",
            "signal_type": "metrics",
            "service_id": "ns/gw",
            "target_identifier": "m1{lbl_a}",
            "supporting_evidence": {"metric_name": "m1"},
            "observed_measurements": {"potential_series_reduction": 100},
            "protection_status": "eligible_for_review",
        },
        {
            "id": "f2",
            "signal_type": "metrics",
            "service_id": "ns/gw",
            "target_identifier": "m1{lbl_b}",
            "supporting_evidence": {"metric_name": "m1"},
            "observed_measurements": {"potential_series_reduction": 80},
            "protection_status": "eligible_for_review",
        },
        # Protected metric & protected error trace MUST NOT contribute to savings
        {
            "id": "f3",
            "signal_type": "metrics",
            "service_id": "ns/gw",
            "target_identifier": "m2{le}",
            "supporting_evidence": {"metric_name": "m2"},
            "observed_measurements": {"potential_series_reduction": 50},
            "protection_status": "protected",
        },
        {
            "id": "f4",
            "signal_type": "traces",
            "service_id": "ns/gw",
            "target_identifier": "POST /checkout#err",
            "observed_measurements": {"share_of_inspected_traces": 0.5},
            "protection_status": "protected",
        },
        {
            "id": "f5",
            "signal_type": "logs",
            "service_id": "ns/gw",
            "target_identifier": "INFO:unk",
            "observed_measurements": {"share_of_inspected_logs": 0.4},
            "protection_status": "unknown_eligibility",
        },
    ]

    sav = SavingsEstimator().estimate_savings(
        cost_snapshot=snap, pricing=pricing, findings=findings
    )
    assert sav["protected_findings_excluded"] == 3
    assert sav["eligible_findings_used"] == 2
    # Optimistic metric savings = 100 * 0.15 = 15.0000 (not 180 * 0.15)
    assert sav["optimistic_monthly_savings"] == Decimal("15.0000")
    assert sav["conservative_monthly_savings"] <= sav["base_monthly_savings"]
    assert sav["base_monthly_savings"] <= sav["optimistic_monthly_savings"]

    sim = SavingsEstimator().simulate_what_if(
        cost_snapshot=snap,
        pricing=pricing,
        findings=findings,
        healthy_trace_retention_fraction=Decimal("1.0"),
        eligible_log_reduction_fraction=Decimal("0.0"),
        candidate_metric_series_reduction_fraction=Decimal("0.5"),
    )
    assert sim["potential_monthly_savings"] == Decimal("7.5000")
    assert sim["projected_monthly_cost"] == snap.monthly_total_cost - Decimal("7.5000")


async def test_volume_estimator_handles_partial_failure() -> None:
    def prom_ok(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/series":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": [{"service_namespace": "demo", "service_name": "gw"}],
                },
            )
        return httpx.Response(
            200, json={"status": "success", "data": {"resultType": "vector", "result": []}}
        )

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    prom = PrometheusClient(
        base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(prom_ok)
    )
    loki = LokiClient(
        base_url="http://127.0.0.1:3100", transport=httpx.MockTransport(down), max_retries=0
    )
    tempo = TempoClient(
        base_url="http://127.0.0.1:3200", transport=httpx.MockTransport(down), max_retries=0
    )
    now = datetime.now(UTC)
    try:
        vol = await VolumeEstimator(prometheus=prom, loki=loki, tempo=tempo).estimate(
            start=now - timedelta(minutes=15), end=now, pricing=PricingProfileSpec()
        )
        assert vol.metrics_available is True
        assert vol.logs_available is False
        assert vol.traces_available is False
        snap = CostEstimator().estimate_costs(
            volumes=vol, pricing=PricingProfileSpec(), pricing_profile_id="p1"
        )
        assert snap.completeness == "partial"
        assert snap.signal_breakdown["logs"]["available"] is False
    finally:
        await prom.aclose()
        await loki.aclose()
        await tempo.aclose()
