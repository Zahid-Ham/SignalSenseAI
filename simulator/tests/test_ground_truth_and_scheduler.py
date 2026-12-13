"""Unit tests for ground-truth recording, classification, scheduler bounds, and CLI."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from simulator.cli import main as cli_main
from simulator.config import resolve_safe_output_dir
from simulator.ground_truth import GroundTruthWriter, classify_outcome, compute_summary
from simulator.models import RequestMix, ScenarioConfig, WorkloadPhase
from simulator.traffic_generator import build_workload_plan, execute_workload_plan
from simulator.workload_runner import run_workload


def test_outcome_classification_matrix() -> None:
    assert classify_outcome(executed=False, status_code=None, error_category=None) == (
        "skipped",
        False,
        False,
        False,
    )
    assert classify_outcome(executed=True, status_code=201, error_category=None) == (
        "success",
        False,
        False,
        False,
    )
    assert classify_outcome(executed=True, status_code=402, error_category=None) == (
        "business_decline",
        False,
        True,
        False,
    )
    assert classify_outcome(executed=True, status_code=403, error_category=None) == (
        "validation_or_business_reject",
        False,
        False,
        False,
    )
    assert classify_outcome(executed=True, status_code=404, error_category=None) == (
        "not_found",
        False,
        False,
        False,
    )
    assert classify_outcome(executed=True, status_code=502, error_category=None) == (
        "downstream_error",
        True,
        False,
        False,
    )
    assert classify_outcome(executed=True, status_code=504, error_category=None) == (
        "timeout",
        True,
        False,
        True,
    )
    assert classify_outcome(executed=True, status_code=None, error_category="timeout") == (
        "timeout",
        True,
        False,
        True,
    )
    assert classify_outcome(executed=True, status_code=None, error_category="ConnectError") == (
        "network_error",
        True,
        False,
        False,
    )


def test_safe_output_path_and_no_overwrite(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        resolve_safe_output_dir(tmp_path, allow_external=False)

    writer = GroundTruthWriter(tmp_path, "run-1")
    writer.close()
    with pytest.raises(FileExistsError):
        GroundTruthWriter(tmp_path, "run-1")


def test_mocked_execution_summary_and_files(tmp_path: Path) -> None:
    scenario = ScenarioConfig(
        name="mock_test",
        description="Mocked test run",
        seed=7,
        max_concurrency=3,
        max_total_requests=10,
        request_mix=RequestMix(checkout_weight=1.0, user_lookup_weight=0.0),
        phases=[
            WorkloadPhase(
                name="p1",
                duration_seconds=0.2,
                target_rps=25.0,
                technical_error_prob=0.2,
                payment_decline_prob=0.2,
            )
        ],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        fm = body.get("fault_mode", "none")
        if fm == "technical_error":
            return httpx.Response(502, json={"status": "failed_unavailable"})
        if fm == "payment_decline":
            return httpx.Response(402, json={"status": "payment_declined"})
        return httpx.Response(201, json={"status": "completed"})

    transport = httpx.MockTransport(handler)
    summary = run_workload(
        scenario,
        output_dir=tmp_path,
        allow_external_output=True,
        skip_preflight=True,
        transport=transport,
    )
    assert summary.completion_status == "completed"
    assert summary.planned_request_count == 5
    assert summary.executed_request_count == 5
    assert summary.trace_id_coverage_count == 5
    assert summary.max_observed_concurrency <= 3

    run_dir = Path(summary.output_dir)
    for fname in (
        "manifest.json",
        "scenario.json",
        "workload-plan.json",
        "requests.jsonl",
        "summary.json",
        "requests.csv",
    ):
        assert (run_dir / fname).is_file()

    lines = (run_dir / "requests.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 5


def test_interruption_marks_partial_run(tmp_path: Path) -> None:
    scenario = ScenarioConfig(
        name="interrupt_test",
        description="Test graceful interruption",
        seed=1,
        max_concurrency=2,
        phases=[WorkloadPhase(name="p1", duration_seconds=2.0, target_rps=5.0)],
    )
    plan, fp = build_workload_plan(scenario)
    stop_event = asyncio.Event()
    stop_event.set()

    records, _, interrupted = asyncio.run(
        execute_workload_plan(
            run_id="run-int",
            scenario=scenario,
            planned_requests=plan,
            workload_plan_fingerprint=fp,
            stop_event=stop_event,
        )
    )
    assert interrupted is True
    assert len(records) == 0

    summary = compute_summary(
        run_id="run-int",
        scenario=scenario,
        workload_plan_fingerprint=fp,
        config_fingerprint="cfg",
        started_at_utc=datetime.now(UTC),
        ended_at_utc=datetime.now(UTC),
        planned_requests=plan,
        records=records,
        max_observed_concurrency=0,
        output_dir=tmp_path,
        completion_status="interrupted",
    )
    assert summary.completion_status == "interrupted"


def test_cli_list_validate_and_dry_run() -> None:
    assert cli_main(["list-scenarios"]) == 0
    assert cli_main(["validate", "--scenario", "normal_traffic"]) == 0
    assert cli_main(["plan", "--scenario", "combined_incident", "--seed", "42"]) == 0
    assert cli_main(["run", "--scenario", "normal_traffic", "--dry-run"]) == 0
    assert cli_main(["validate", "--scenario", "nonexistent_scenario"]) == 2
