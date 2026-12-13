"""Persistence, Alembic migration, review lifecycle, and REST API tests for Command 12."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from app.core.config import Settings, get_settings
from app.main import create_app
from app.models.analysis import AnalysisRunRecord, WasteFindingRecord
from app.models.incident import (
    DetectionEvaluationRecord,
    IncidentRecord,
    ServiceHealthSnapshotRecord,
)
from fastapi.testclient import TestClient


def _apply_migrations(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    migrations_dir = Path(__file__).resolve().parents[2] / "app" / "db" / "migrations"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    get_settings.cache_clear()
    cfg = Config()
    cfg.set_main_option("script_location", str(migrations_dir))
    command.upgrade(cfg, "head")
    get_settings.cache_clear()


def test_recommendation_generation_dedup_reevaluate_and_review_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "rec_test.db"
    _apply_migrations(db_path, monkeypatch)

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_path.as_posix()}",
        integration_max_retries=0,
    )
    app = create_app(settings)

    with TestClient(app) as client:
        now = datetime.now(UTC)
        # Seed analysis run + finding + healthy evaluation
        with app.state.session_factory() as session:
            session.add(
                AnalysisRunRecord(
                    id="arun-1",
                    analysis_type="waste_detection",
                    requested_signals=["logs"],
                    requested_services=[],
                    window_start=now - timedelta(minutes=15),
                    window_end=now,
                    algorithm_version="1.0.0",
                    config_fingerprint="fp",
                    status="completed",
                    started_at=now - timedelta(seconds=5),
                    completed_at=now,
                    findings_count=1,
                )
            )
            session.add(
                WasteFindingRecord(
                    id="wf-1",
                    analysis_run_id="arun-1",
                    finding_key="logs:repetitive:demo/api-gateway:t1",
                    signal_type="logs",
                    finding_category="explicit_demo_noise_log",
                    service_id="demo/api-gateway",
                    service_name="api-gateway",
                    service_namespace="demo",
                    target_identifier="INFO:t1",
                    title="Repetitive INFO noise log",
                    explanation="Repeated 50x.",
                    observed_measurements={
                        "group_occurrences_in_sample": 50,
                        "share_of_inspected_logs": 0.25,
                    },
                    supporting_evidence={"template_id": "t1", "severity": "INFO"},
                    measurement_units="log_records",
                    sample_size=200,
                    measurement_completeness="sampled",
                    waste_severity="medium",
                    confidence="high",
                    diagnostic_risk="low",
                    protection_status="eligible_for_review",
                )
            )
            session.add(
                DetectionEvaluationRecord(
                    id="eval-1",
                    started_at=now - timedelta(seconds=2),
                    completed_at=now,
                    window_start=now - timedelta(minutes=2),
                    window_end=now,
                    services_evaluated=1,
                    successful_observations=1,
                    config_fingerprint="fp",
                    status="completed",
                )
            )
            session.add(
                ServiceHealthSnapshotRecord(
                    id="sh-1",
                    evaluation_id="eval-1",
                    service_id="demo/api-gateway",
                    service_name="api-gateway",
                    service_namespace="demo",
                    health_state="healthy",
                    completeness="complete",
                    confidence="high",
                    observed_at=now,
                )
            )
            session.commit()

        # 1) Generate recommendations
        g1 = client.post("/api/v1/recommendations/generate", json={"analysis_run_id": "arun-1"})
        assert g1.status_code == 201
        assert g1.json()["eligible_count"] == 1

        recs = client.get("/api/v1/recommendations?eligibility_status=eligible_for_review").json()
        assert recs["total"] == 1
        rec_id = recs["recommendations"][0]["id"]
        assert recs["recommendations"][0]["version"] == 1

        # 2) Repeated generation supersedes v1 with v2 (no duplicate open recommendations)
        g2 = client.post("/api/v1/recommendations/generate", json={"analysis_run_id": "arun-1"})
        assert g2.status_code == 201
        recs2 = client.get("/api/v1/recommendations?review_status=open").json()
        assert recs2["total"] == 1
        rec2_id = recs2["recommendations"][0]["id"]
        assert recs2["recommendations"][0]["version"] == 2
        assert (
            client.get(f"/api/v1/recommendations/{rec_id}").json()["review_status"] == "superseded"
        )

        # 3) Incident-aware reevaluation: active incident blocks recommendation
        with app.state.session_factory() as session:
            session.add(
                IncidentRecord(
                    id="inc-1",
                    fingerprint="fp-inc",
                    service_id="demo/api-gateway",
                    service_name="api-gateway",
                    service_namespace="demo",
                    category="technical_error_incident",
                    severity="critical",
                    lifecycle_state="active",
                    title="Active error incident",
                    summary="Errors spiked",
                    first_observed_at=now,
                    latest_observed_at=now,
                    config_fingerprint="fp",
                )
            )
            session.commit()

        re1 = client.post(f"/api/v1/recommendations/{rec2_id}/reevaluate")
        assert re1.status_code == 200
        assert re1.json()["eligibility_status"] == "blocked_active_incident"

        # 4) Review & dismiss lifecycle
        rev = client.post(
            f"/api/v1/recommendations/{rec2_id}/review",
            json={"review_notes": "Checking template usage."},
        )
        assert rev.status_code == 200
        assert rev.json()["review_status"] == "under_review"

        dis = client.post(
            f"/api/v1/recommendations/{rec2_id}/dismiss",
            json={"dismissal_reason": "Not needed right now."},
        )
        assert dis.status_code == 200
        assert dis.json()["review_status"] == "dismissed"

        # 5) Summary, runs, evidence, history, policy-handoff, 404, OpenAPI
        assert client.get("/api/v1/recommendations/summary").status_code == 200
        assert client.get("/api/v1/recommendations/runs").json()["total"] == 2
        assert client.get(f"/api/v1/recommendations/{rec2_id}/evidence").status_code == 200
        assert len(client.get(f"/api/v1/recommendations/{rec2_id}/history").json()) >= 4
        assert client.get(f"/api/v1/recommendations/{rec2_id}/policy-handoff").status_code == 200
        assert client.get("/api/v1/recommendations/nonexistent").status_code == 404
        paths = client.get("/openapi.json").json()["paths"]
        assert "/api/v1/recommendations/generate" in paths
        assert "/api/v1/recommendations/{recommendation_id}/policy-handoff" in paths
