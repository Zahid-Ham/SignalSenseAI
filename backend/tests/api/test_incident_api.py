"""Persistence, Alembic migration, scheduler, and REST API tests for Command 11."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from app.core.config import Settings, get_settings
from app.integrations.prometheus_client import PrometheusClient
from app.intelligence.anomaly_detection.health_metrics import HealthMetricsCollector
from app.intelligence.anomaly_detection.thresholds import IncidentDetectionThresholds
from app.main import create_app
from fastapi.testclient import TestClient


def _apply_migrations(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    migrations_dir = Path(__file__).resolve().parents[2] / "app" / "db" / "migrations"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    get_settings.cache_clear()
    cfg = Config()
    cfg.set_main_option("script_location", str(migrations_dir))
    command.upgrade(cfg, "head")
    get_settings.cache_clear()


def test_incident_lifecycle_deduplication_recovery_and_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "incident_test.db"
    _apply_migrations(db_path, monkeypatch)

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_path.as_posix()}",
        integration_max_retries=0,
        incident_scheduler_enabled=False,
    )
    app = create_app(settings)

    mode = {"err": "10", "p95": "40", "down": False}

    def prom_handler(request: httpx.Request) -> httpx.Response:
        if mode["down"]:
            raise httpx.ConnectError("Prometheus down")
        q = request.url.params.get("query", "")
        if "demo_http_requests_total" in q and "increase" in q:
            val = "40"
        elif "demo_http_requests_total" in q and "rate" in q:
            val = "0.5"
        elif "demo_http_technical_errors_total" in q:
            val = mode["err"]
        elif "demo_http_request_duration_ms_milliseconds_count" in q:
            val = "40"
        elif "histogram_quantile" in q:
            val = mode["p95"]
        else:
            val = "0"
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [
                        {
                            "metric": {
                                "service_namespace": "signalsense-demo",
                                "service_name": "payment-service",
                            },
                            "value": [1700000000, val],
                        }
                    ],
                },
            },
        )

    with TestClient(app) as client:
        # Scheduler must be disabled in tests
        assert app.state.incident_scheduler._started is False

        t_cfg = IncidentDetectionThresholds(
            recovery_hold_seconds=0,
            min_consecutive_healthy_for_recovery=2,
        )
        app.state.incident_service._t = t_cfg
        app.state.incident_service._sm._t = t_cfg
        app.state.incident_service._recovery._t = t_cfg
        app.state.incident_service._collector = HealthMetricsCollector(
            prometheus=PrometheusClient(
                base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(prom_handler)
            ),
            collector=None,
            thresholds=t_cfg,
        )
        app.state.incident_service._loki = None
        app.state.incident_service._tempo = None

        # 1) Critical error rate (10/40 = 25% >= 15%) -> immediate active incident
        r1 = client.post(
            "/api/v1/incidents/evaluate", json={"include_supplementary_evidence": False}
        )
        assert r1.status_code == 200
        assert r1.json()["incidents_created"] == 1

        active = client.get("/api/v1/incidents/active").json()
        assert active["total"] == 1
        inc_id = active["incidents"][0]["id"]
        assert active["incidents"][0]["lifecycle_state"] == "active"

        # 2) Repeated evaluation -> deduplicated, no second incident created
        r2 = client.post(
            "/api/v1/incidents/evaluate", json={"include_supplementary_evidence": False}
        )
        assert r2.json()["incidents_created"] == 0
        assert r2.json()["incidents_updated"] == 1
        assert client.get("/api/v1/incidents/active").json()["total"] == 1

        # 3) Failed evaluation when Prometheus down does NOT reset active incident!
        mode["down"] = True
        r_fail = client.post(
            "/api/v1/incidents/evaluate", json={"include_supplementary_evidence": False}
        )
        assert r_fail.status_code == 200
        assert r_fail.json()["status"] == "failed"
        assert client.get("/api/v1/incidents/active").json()["total"] == 1
        mode["down"] = False

        # 4) Recovery: 2 healthy observations -> recovering -> resolved
        mode["err"] = "0"
        client.post("/api/v1/incidents/evaluate", json={"include_supplementary_evidence": False})
        assert client.get(f"/api/v1/incidents/{inc_id}").json()["lifecycle_state"] == "recovering"

        r4 = client.post(
            "/api/v1/incidents/evaluate", json={"include_supplementary_evidence": False}
        )
        assert r4.json()["incidents_resolved"] == 1
        assert client.get(f"/api/v1/incidents/{inc_id}").json()["lifecycle_state"] == "resolved"

        # 5) Timeline, evidence, service health, governor contract, and OpenAPI
        assert len(client.get(f"/api/v1/incidents/{inc_id}/timeline").json()) >= 3
        assert client.get(f"/api/v1/incidents/{inc_id}/evidence").status_code == 200
        assert client.get("/api/v1/incidents/summary").status_code == 200
        assert (
            client.get("/api/v1/incidents/governor-contract").json()["global_health_state"]
            == "healthy"
        )
        assert client.get("/api/v1/services/health").json()["total"] == 1
        assert (
            client.get("/api/v1/services/signalsense-demo/payment-service/health").json()[
                "health_state"
            ]
            == "healthy"
        )
        assert client.get("/api/v1/incidents/nonexistent").status_code == 404
        paths = client.get("/openapi.json").json()["paths"]
        assert "/api/v1/incidents/evaluate" in paths
        assert "/api/v1/services/health" in paths


async def test_scheduler_start_shutdown_and_concurrency_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "sched_test.db"
    _apply_migrations(db_path, monkeypatch)

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_path.as_posix()}",
        incident_scheduler_enabled=True,
        integration_max_retries=0,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        assert app.state.incident_scheduler._started is True
        # Acquire eval lock to verify single-flight ConflictError (409)
        await app.state.incident_service._eval_lock.acquire()
        try:
            resp = client.post("/api/v1/incidents/evaluate", json={})
            assert resp.status_code == 409
        finally:
            app.state.incident_service._eval_lock.release()
    assert app.state.incident_scheduler._started is False
