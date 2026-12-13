"""Persistence, Alembic migration, and REST API tests for Command 9 waste analysis."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from app.core.config import Settings, get_settings
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient
from app.integrations.tempo_client import TempoClient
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


def test_alembic_migration_and_analysis_api_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "analysis_test.db"
    _apply_migrations(db_path, monkeypatch)

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_path.as_posix()}",
        integration_max_retries=0,
    )
    app = create_app(settings)

    series_data = [
        {
            "__name__": "demo_noise_high_cardinality_events_total",
            "service_namespace": "signalsense-demo",
            "service_name": "api-gateway",
            "synthetic_session_id": f"sess-{i:04d}",
        }
        for i in range(12)
    ]

    def prom_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/series":
            return httpx.Response(200, json={"status": "success", "data": series_data})
        return httpx.Response(
            200, json={"status": "success", "data": {"resultType": "vector", "result": []}}
        )

    def loki_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/loki/api/v1/query":
            return httpx.Response(
                200, json={"status": "success", "data": {"resultType": "vector", "result": []}}
            )
        return httpx.Response(
            200, json={"status": "success", "data": {"resultType": "streams", "result": []}}
        )

    def tempo_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"traces": []})

    with TestClient(app) as client:
        # Swap integration clients to mocked HTTPX transports for isolated API test
        app.state.analysis_service._analyzer._cardinality._prometheus = PrometheusClient(
            base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(prom_handler)
        )
        app.state.analysis_service._analyzer._logs._loki = LokiClient(
            base_url="http://127.0.0.1:3100", transport=httpx.MockTransport(loki_handler)
        )
        app.state.analysis_service._analyzer._traces._tempo = TempoClient(
            base_url="http://127.0.0.1:3200", transport=httpx.MockTransport(tempo_handler)
        )
        app.state.analysis_service._analyzer._traces._collector = None

        # 1) Create analysis run
        resp = client.post(
            "/api/v1/analysis/runs",
            json={"signals": ["metrics", "logs", "traces"], "window": "15m"},
        )
        assert resp.status_code == 201
        created = resp.json()
        run_id = created["id"]
        assert created["status"] == "completed"
        assert created["findings_count"] >= 1
        finding_id = created["findings"][0]["id"]

        # 2) List runs & get run detail
        runs_resp = client.get("/api/v1/analysis/runs?limit=10&offset=0")
        assert runs_resp.status_code == 200
        assert runs_resp.json()["total"] == 1

        detail_resp = client.get(f"/api/v1/analysis/runs/{run_id}")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["id"] == run_id

        # 3) List & filter findings
        run_findings_resp = client.get(
            f"/api/v1/analysis/runs/{run_id}/findings?signal=metrics&protection_status=eligible_for_review"
        )
        assert run_findings_resp.status_code == 200
        assert run_findings_resp.json()["total"] >= 1

        all_findings_resp = client.get(
            f"/api/v1/analysis/findings?analysis_id={run_id}&limit=1&offset=0"
        )
        assert all_findings_resp.status_code == 200
        assert len(all_findings_resp.json()["findings"]) == 1

        finding_resp = client.get(f"/api/v1/analysis/findings/{finding_id}")
        assert finding_resp.status_code == 200
        assert finding_resp.json()["id"] == finding_id

        # 4) Invalid inputs and 404s
        assert (
            client.post("/api/v1/analysis/runs", json={"signals": ["invalid"]}).status_code == 422
        )
        assert (
            client.post("/api/v1/analysis/runs", json={"service_names": ["<root>"]}).status_code
            == 422
        )
        assert client.get("/api/v1/analysis/runs/nonexistent-id").status_code == 404
        assert client.get("/api/v1/analysis/findings/nonexistent-id").status_code == 404

        # 5) OpenAPI schema includes analysis paths
        openapi = client.get("/openapi.json").json()
        assert "/api/v1/analysis/runs" in openapi["paths"]
        assert "/api/v1/analysis/findings" in openapi["paths"]
