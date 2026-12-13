"""Restricted host-side evaluation runner script for reproducible before/after runs (Command 15)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.core.config import get_settings  # noqa: E402
from app.db.session import create_db_engine, create_session_factory  # noqa: E402
from app.intelligence.evaluation.baseline_capture import TelemetryMeasurementCollector  # noqa: E402
from app.intelligence.evaluation.models import WorkloadCaptureMetadata  # noqa: E402
from app.intelligence.evaluation.retention_analyzer import (  # noqa: E402
    evaluate_trace_retention_from_ground_truth,
)
from app.policies.config_registry import ConfigRegistry  # noqa: E402
from app.services.audit_service import AuditService  # noqa: E402
from app.services.evaluation_service import EvaluationService  # noqa: E402

PY_EXE = str(REPO_ROOT / "backend" / ".venv" / "Scripts" / "python.exe")


def run_simulator_workload(scenario: str, duration: int, seed: int) -> WorkloadCaptureMetadata:
    proc = subprocess.run(
        [
            PY_EXE,
            "-m",
            "simulator",
            "run",
            "--scenario",
            scenario,
            "--duration",
            str(duration),
            "--seed",
            str(seed),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    idx = proc.stdout.find("{")
    data = json.loads(proc.stdout[idx:])
    return WorkloadCaptureMetadata(
        run_id=data["run_id"],
        scenario_name=data["scenario_name"],
        scenario_version=data["scenario_version"],
        seed=int(data["seed"]),
        workload_plan_fingerprint=data["workload_plan_fingerprint"],
        started_at=datetime.fromisoformat(data["started_at_utc"].replace("Z", "+00:00")),
        ended_at=datetime.fromisoformat(data["ended_at_utc"].replace("Z", "+00:00")),
        planned_duration_s=float(data["planned_duration_s"]),
        actual_duration_s=float(data["actual_duration_s"]),
        planned_request_count=int(data["planned_request_count"]),
        completed_request_count=int(data["completed_request_count"]),
        successful_request_count=int(data["successful_request_count"]),
        technical_failure_count=int(data["technical_failure_count"]),
        business_decline_count=int(data["business_decline_count"]),
        achieved_rps=float(data["achieved_rps"]),
        mean_duration_ms=float(data["mean_duration_ms"]),
        p95_duration_ms=float(data["p95_duration_ms"]),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a reproducible SignalSense evaluation.")
    parser.add_argument("--evaluation-id", default=None)
    parser.add_argument("--scenario", default="log_overload")
    parser.add_argument("--duration", type=int, default=10)
    parser.add_argument("--seed", type=int, default=1501)
    parser.add_argument("--name", default="CLI Reproducible Evaluation")
    args = parser.parse_args()

    settings = get_settings()
    engine = create_db_engine(settings)
    sf = create_session_factory(engine)
    registry = ConfigRegistry(collector_dir=REPO_ROOT / "infrastructure" / "otel-collector")
    collector = TelemetryMeasurementCollector(
        prometheus_url=settings.prometheus_url,
        loki_url=settings.loki_url,
        tempo_url=settings.tempo_url,
    )
    svc = EvaluationService(settings=settings, session_factory=sf, audit_service=AuditService(sf))

    try:
        wl = run_simulator_workload(args.scenario, args.duration, args.seed)
        time.sleep(5)
        gt_dir = REPO_ROOT / "data" / "ground-truth" / wl.run_id
        snap = collector.capture(
            phase="baseline",
            config_hash=registry.get_active_hash() or "",
            workload=wl,
            window_start=wl.started_at,
            window_end=wl.ended_at + timedelta(seconds=2),
            ground_truth_dir=gt_dir,
        )
        ret = evaluate_trace_retention_from_ground_truth(
            ground_truth_jsonl=gt_dir / "requests.jsonl",
            tempo_url=settings.tempo_url,
        )
        res = svc.record_experiment_result(
            evaluation_id=args.evaluation_id,
            name=args.name,
            description=f"CLI evaluation for {args.scenario} (seed={args.seed})",
            experiment_type="diagnostic_retention",
            scenario_name=args.scenario,
            seed=args.seed,
            baseline=snap,
            retention_results=ret,
        )
        print(
            f"EVALUATION_DONE id={res['id']} status={res['status']} reports={res['report_paths']}"
        )
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
