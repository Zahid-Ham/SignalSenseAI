"""Unit tests for deterministic workload planning, scenario validation, and trace IDs."""

import pytest
from pydantic import ValidationError
from simulator.models import RequestMix, ScenarioConfig, WorkloadPhase
from simulator.scenario_loader import (
    compute_config_fingerprint,
    list_scenario_names,
    load_scenario,
)
from simulator.traffic_generator import build_workload_plan, generate_w3c_trace_context


def test_all_seven_scenarios_validate_and_plan() -> None:
    names = list_scenario_names()
    assert names == [
        "combined_incident",
        "flash_sale",
        "high_cardinality",
        "latency_spike",
        "log_overload",
        "normal_traffic",
        "payment_failure",
    ]
    for name in names:
        scenario = load_scenario(name)
        plan, fp = build_workload_plan(scenario)
        assert len(plan) > 0
        assert len(fp) == 64


def test_determinism_identical_and_different_seeds() -> None:
    s1_a = load_scenario("payment_failure", seed_override=123)
    s1_b = load_scenario("payment_failure", seed_override=123)
    s2 = load_scenario("payment_failure", seed_override=456)

    plan1_a, fp1_a = build_workload_plan(s1_a)
    plan1_b, fp1_b = build_workload_plan(s1_b)
    plan2, fp2 = build_workload_plan(s2)

    assert compute_config_fingerprint(s1_a) == compute_config_fingerprint(s1_b)
    assert fp1_a == fp1_b
    assert plan1_a == plan1_b
    assert fp1_a != fp2
    assert [r.intended_fault_mode for r in plan1_a] != [r.intended_fault_mode for r in plan2]


def test_trace_identities_unique_across_runs() -> None:
    t1, s1, h1 = generate_w3c_trace_context("run-aaa", 0)
    t2, s2, h2 = generate_w3c_trace_context("run-bbb", 0)
    assert t1 != t2
    assert s1 != s2
    assert h1.startswith("00-") and h1.endswith("-01")
    assert h2.startswith("00-") and h2.endswith("-01")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"target_url": "https://example.com"},
        {"target_url": "http://192.168.1.50:8001"},
        {"target_url": "http://127.0.0.1:9999"},
        {"max_concurrency": 0},
        {"max_concurrency": 100},
        {"max_total_requests": 5000},
        {
            "request_mix": RequestMix(checkout_weight=0.5, user_lookup_weight=0.5)
        },  # valid base check
    ],
)
def test_invalid_scenario_urls_and_limits_rejected(kwargs: dict[str, object]) -> None:
    if "request_mix" in kwargs:
        # Verify valid mix does not raise, and zero mix does raise
        with pytest.raises(ValidationError):
            RequestMix(checkout_weight=0.0, user_lookup_weight=0.0, order_create_weight=0.0)
        return
    with pytest.raises(ValidationError):
        ScenarioConfig(
            name="bad",
            description="invalid test",
            phases=[WorkloadPhase(name="p1", duration_seconds=5, target_rps=1.0)],
            **kwargs,  # type: ignore[arg-type]
        )


def test_invalid_phase_probabilities_and_latency_rejected() -> None:
    with pytest.raises(ValidationError):
        WorkloadPhase(
            name="bad_probs",
            duration_seconds=5,
            target_rps=1.0,
            technical_error_prob=0.6,
            payment_decline_prob=0.5,
        )
    with pytest.raises(ValidationError):
        WorkloadPhase(
            name="slow_without_latency",
            duration_seconds=5,
            target_rps=1.0,
            slow_prob=0.5,
            latency_ms=0,
        )
    with pytest.raises(ValidationError):
        WorkloadPhase(
            name="excessive_latency",
            duration_seconds=5,
            target_rps=1.0,
            slow_prob=0.5,
            latency_ms=9000,
        )
