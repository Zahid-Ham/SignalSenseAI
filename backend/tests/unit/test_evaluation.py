"""Unit tests for Before-and-After Evaluation Engine (Command 15)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import respx
from app.intelligence.evaluation.comparison_engine import (
    compare_snapshots,
    compute_signal_reduction,
)
from app.intelligence.evaluation.models import (
    TelemetryCaptureSnapshot,
    WorkloadCaptureMetadata,
)
from app.intelligence.evaluation.report_generator import export_evaluation_artifacts
from app.intelligence.evaluation.retention_analyzer import (
    evaluate_trace_retention_from_ground_truth,
)
from app.intelligence.evaluation.workload_comparability import validate_workload_comparability


def _wl(
    *,
    run_id: str = "r1",
    scenario: str = "log_overload",
    seed: int = 101,
    plan: str = "fp-1",
    completed: int = 50,
) -> WorkloadCaptureMetadata:
    now = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    return WorkloadCaptureMetadata(
        run_id=run_id,
        scenario_name=scenario,
        seed=seed,
        workload_plan_fingerprint=plan,
        started_at=now,
        ended_at=now + timedelta(seconds=10),
        planned_duration_s=10.0,
        actual_duration_s=10.0,
        planned_request_count=completed,
        completed_request_count=completed,
        successful_request_count=completed,
        technical_failure_count=0,
        business_decline_count=0,
        achieved_rps=completed / 10.0,
        mean_duration_ms=25.0,
        p95_duration_ms=45.0,
    )


def test_comparability_and_signal_reduction_edge_cases() -> None:
    b_wl = _wl(run_id="b1", completed=50)
    o_wl_ok = _wl(run_id="o1", completed=50)
    c_ok = validate_workload_comparability(b_wl, o_wl_ok)
    assert c_ok.comparable is True and c_ok.status == "comparable"

    o_wl_norm = _wl(run_id="o2", completed=100)
    c_norm = validate_workload_comparability(b_wl, o_wl_norm)
    assert c_norm.comparable is True and c_norm.status == "comparable_with_normalisation"

    o_wl_bad = _wl(run_id="o3", seed=999)
    c_bad = validate_workload_comparability(b_wl, o_wl_bad)
    assert c_bad.comparable is False and c_bad.status == "inconclusive"

    # Zero denominator, missing data, negative reduction, and normalised reduction
    assert (
        compute_signal_reduction(
            name="zero",
            unit="logs",
            baseline_value=0.0,
            optimised_value=0.0,
            baseline_requests=50,
            optimised_requests=50,
        ).status
        == "inconclusive"
    )
    assert (
        compute_signal_reduction(
            name="missing",
            unit="logs",
            baseline_value=None,
            optimised_value=10.0,
            baseline_requests=50,
            optimised_requests=50,
        ).status
        == "unavailable"
    )
    neg = compute_signal_reduction(
        name="neg",
        unit="logs",
        baseline_value=100.0,
        optimised_value=120.0,
        baseline_requests=50,
        optimised_requests=50,
    )
    assert neg.reduction_pct == -20.0
    norm = compute_signal_reduction(
        name="norm",
        unit="logs",
        baseline_value=100.0,
        optimised_value=100.0,
        baseline_requests=50,
        optimised_requests=100,
    )
    assert norm.normalised_reduction_pct == 50.0


def test_compare_snapshots_and_export_artifacts(tmp_path: Path) -> None:
    now = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    b_wl = _wl(run_id="b1", completed=50)
    o_wl = _wl(run_id="o1", completed=50)
    b_snap = TelemetryCaptureSnapshot(
        phase="baseline",
        config_hash="base-hash",
        window_start=now,
        window_end=now + timedelta(seconds=12),
        workload=b_wl,
        eligible_noise_logs=100,
        protected_logs=110,
        estimated_log_bytes=40000,
        http_requests_increase=150.0,
        observed_traces=50,
    )
    o_snap = TelemetryCaptureSnapshot(
        phase="optimised",
        config_hash="opt-hash",
        policy_id="pol-1",
        deployment_id="dep-1",
        window_start=now,
        window_end=now + timedelta(seconds=12),
        workload=o_wl,
        eligible_noise_logs=0,
        protected_logs=110,
        estimated_log_bytes=20000,
        http_requests_increase=150.0,
        observed_traces=50,
    )
    comp = compare_snapshots(
        baseline=b_snap,
        optimised=o_snap,
        comparability=validate_workload_comparability(b_wl, o_wl),
        retention_results=[],
    )
    by_name = {s.name: s for s in comp.signal_comparisons}
    assert by_name["eligible_synthetic_noise_logs"].reduction_pct == 100.0
    assert by_name["protected_logs"].reduction_pct == 0.0
    assert by_name["healthy_trace_tail_sampling"].status == "not_supported"
    assert comp.financial_comparison.achieved_log_savings_pct == 50.0

    paths = export_evaluation_artifacts(
        evaluation_id="eval-test-1",
        evaluation_data={
            "id": "eval-test-1",
            "name": "Test",
            "comparison": comp.model_dump(mode="json"),
        },
        evaluations_dir=tmp_path / "evals",
        exports_dir=tmp_path / "exports",
    )
    assert Path(paths["json_report_path"]).exists()
    assert Path(paths["csv_export_path"]).exists()
    assert Path(paths["markdown_report_path"]).exists()


@respx.mock
def test_ground_truth_retention_analyzer(tmp_path: Path) -> None:
    gt_file = tmp_path / "requests.jsonl"
    gt_file.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "trace_id": "t-healthy-1",
                        "outcome_category": "success",
                        "expected_fault_mode": "none",
                        "duration_ms": 20,
                    }
                ),
                json.dumps(
                    {
                        "trace_id": "t-err-1",
                        "outcome_category": "technical_failure",
                        "expected_fault_mode": "technical_error",
                        "duration_ms": 30,
                    }
                ),
                json.dumps(
                    {
                        "trace_id": "t-slow-1",
                        "outcome_category": "success",
                        "expected_fault_mode": "slow",
                        "duration_ms": 800,
                    }
                ),
            ]
        ),
        encoding="utf-8",
    )
    respx.get("http://127.0.0.1:3200/api/traces/t-healthy-1").mock(
        return_value=httpx.Response(200, json={"batches": [{"scopeSpans": [{"spans": [{}, {}]}]}]})
    )
    respx.get("http://127.0.0.1:3200/api/traces/t-err-1").mock(
        return_value=httpx.Response(
            200, json={"batches": [{"scopeSpans": [{"spans": [{}, {}, {}]}]}]}
        )
    )
    respx.get("http://127.0.0.1:3200/api/traces/t-slow-1").mock(return_value=httpx.Response(404))

    res = evaluate_trace_retention_from_ground_truth(ground_truth_jsonl=gt_file)
    by_cat = {r.category: r for r in res}
    assert by_cat["technical_error"].retention_pct == 100.0
    assert by_cat["technical_error"].status == "verified"
    assert by_cat["slow"].retention_pct == 0.0
    assert by_cat["slow"].status == "degraded"
    assert by_cat["business_decline"].status == "not_tested"
