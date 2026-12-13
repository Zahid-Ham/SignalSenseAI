"""API & persistence tests for the Before-and-After Evaluation Engine (Command 15)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.core.config import Settings
from app.db.base import Base
from app.intelligence.evaluation.models import (
    RetentionCategoryResult,
    TelemetryCaptureSnapshot,
    WorkloadCaptureMetadata,
)
from app.main import create_app
from fastapi.testclient import TestClient


def test_evaluation_api_persistence_exports_and_cancel(tmp_path: Path) -> None:
    db_path = tmp_path / "test_eval.db"
    settings = Settings(database_url=f"sqlite:///{db_path.as_posix()}")
    app = create_app(settings=settings)

    with TestClient(app) as client:
        Base.metadata.create_all(bind=app.state.db_engine)
        app.state.evaluation_service._evaluations_dir = tmp_path / "evals"
        app.state.evaluation_service._exports_dir = tmp_path / "exports"

        # 1. Create pending evaluation & cancel
        c_resp = client.post(
            "/api/v1/evaluations",
            json={
                "name": "Pending Log Overload Test",
                "description": "Pending evaluation run",
                "experiment_type": "baseline_vs_optimised",
                "scenario_name": "log_overload",
                "seed": 1501,
            },
        )
        assert c_resp.status_code == 201
        pend_id = c_resp.json()["id"]
        assert c_resp.json()["status"] == "pending"
        assert "scripts/run_evaluation.py" in c_resp.json()["operator_command"]
        assert client.post(f"/api/v1/evaluations/{pend_id}/cancel").json()["status"] == "cancelled"

        # 2. Record completed comparison & check all endpoints + exports
        now = datetime.now(UTC)
        wl = WorkloadCaptureMetadata(
            run_id="run-1",
            scenario_name="log_overload",
            seed=1501,
            workload_plan_fingerprint="fp-1",
            started_at=now - timedelta(seconds=12),
            ended_at=now - timedelta(seconds=2),
            planned_duration_s=10.0,
            actual_duration_s=10.0,
            planned_request_count=20,
            completed_request_count=20,
            successful_request_count=20,
            technical_failure_count=0,
            business_decline_count=0,
            achieved_rps=2.0,
            mean_duration_ms=20.0,
            p95_duration_ms=40.0,
        )
        b_snap = TelemetryCaptureSnapshot(
            phase="baseline",
            config_hash="base-h",
            window_start=wl.started_at,
            window_end=wl.ended_at,
            workload=wl,
            eligible_noise_logs=100,
            protected_logs=100,
            estimated_log_bytes=40000,
            http_requests_increase=60.0,
            observed_traces=20,
        )
        o_snap = b_snap.model_copy(
            update={
                "phase": "optimised",
                "config_hash": "opt-h",
                "policy_id": "pol-1",
                "deployment_id": "dep-1",
                "eligible_noise_logs": 0,
                "estimated_log_bytes": 20000,
            }
        )
        ret = [
            RetentionCategoryResult(
                category="technical_error",
                expected_count=5,
                observed_count=5,
                missing_count=0,
                retention_pct=100.0,
                avg_spans_per_trace=31.0,
                status="verified",
            )
        ]
        res = app.state.evaluation_service.record_experiment_result(
            name="Completed Log Overload Comparison",
            description="Comparable log overload evaluation",
            experiment_type="baseline_vs_optimised",
            scenario_name="log_overload",
            seed=1501,
            baseline=b_snap,
            optimised=o_snap,
            retention_results=ret,
        )
        eid = res["id"]

        assert client.get("/api/v1/evaluations").json()["total"] == 2
        assert (
            client.get("/api/v1/evaluations/summary").json()["latest_noise_log_reduction_pct"]
            == 100.0
        )
        assert client.get(f"/api/v1/evaluations/{eid}/comparison").status_code == 200
        assert client.get(f"/api/v1/evaluations/{eid}/retention").status_code == 200
        assert client.get(f"/api/v1/evaluations/{eid}/costs").status_code == 200
        assert client.get(f"/api/v1/evaluations/{eid}/performance").status_code == 200
        assert client.get(f"/api/v1/evaluations/{eid}/timeline").status_code == 200
        assert (
            "Evaluation Report"
            in client.get(f"/api/v1/evaluations/{eid}/report").json()["markdown"]
        )
        assert client.get(f"/api/v1/evaluations/{eid}/export?fmt=csv").status_code == 200
        assert client.get(f"/api/v1/evaluations/{eid}/export?fmt=json").status_code == 200

        ov_sum = app.state.dashboard_service._read_latest_evaluation_summary()
        assert ov_sum is not None
        assert ov_sum["latest_noise_log_reduction_pct"] == 100.0
