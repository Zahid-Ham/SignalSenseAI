"""Persistence, Alembic migration, pricing versioning, and REST API tests for Command 10."""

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
from app.intelligence.cost_estimation.volume_estimator import VolumeEstimator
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


def test_pricing_versioning_cost_snapshots_and_what_if_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "cost_test.db"
    _apply_migrations(db_path, monkeypatch)

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_path.as_posix()}",
        integration_max_retries=0,
    )
    app = create_app(settings)

    def prom_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/series":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": [
                        {
                            "__name__": "m1",
                            "service_namespace": "demo",
                            "service_name": "api-gateway",
                        }
                        for _ in range(10)
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [{"metric": {}, "value": [1700000000, "1000"]}],
                },
            },
        )

    def loki_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/loki/api/v1/query":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "vector",
                        "result": [
                            {
                                "metric": {
                                    "service_namespace": "demo",
                                    "service_name": "api-gateway",
                                },
                                "value": [1700000000, "500"],
                            }
                        ],
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "streams",
                    "result": [
                        {
                            "stream": {"service_namespace": "demo", "service_name": "api-gateway"},
                            "values": [[str(1700000000_000_000_000), "hello world"]],
                        }
                    ],
                },
            },
        )

    def tempo_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "traces": [
                    {
                        "traceID": "a" * 32,
                        "rootServiceName": "api-gateway",
                        "spanSet": {"matched": 5},
                    }
                ]
            },
        )

    with TestClient(app) as client:
        app.state.cost_service._volumes = VolumeEstimator(
            prometheus=PrometheusClient(
                base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(prom_handler)
            ),
            loki=LokiClient(
                base_url="http://127.0.0.1:3100", transport=httpx.MockTransport(loki_handler)
            ),
            tempo=TempoClient(
                base_url="http://127.0.0.1:3200", transport=httpx.MockTransport(tempo_handler)
            ),
        )

        # 1) Default illustrative pricing profile
        p_resp = client.get("/api/v1/pricing")
        assert p_resp.status_code == 200
        p_data = p_resp.json()
        assert p_data["is_illustrative"] is True
        assert p_data["currency"] == "USD"
        orig_snap_id = p_data["snapshot_id"]

        # 2) Create cost snapshot
        c_resp = client.post("/api/v1/costs/estimates", json={"window": "15m"})
        assert c_resp.status_code == 201
        c_data = c_resp.json()
        est_id = c_data["id"]
        orig_monthly = c_data["monthly_total_cost"]
        assert c_data["completeness"] == "complete"
        assert c_data["pricing_snapshot_id"] == orig_snap_id

        # 3) Retrieval endpoints
        assert client.get("/api/v1/costs").status_code == 200
        assert client.get("/api/v1/costs/breakdown").status_code == 200
        assert client.get("/api/v1/costs/services").status_code == 200
        assert client.get(f"/api/v1/costs/estimates/{est_id}").status_code == 200
        assert client.get("/api/v1/costs/estimates").json()["total"] == 1
        assert client.get("/api/v1/costs/savings").status_code == 200

        # 4) What-if simulation + invalid fraction rejection
        sim_resp = client.post(
            "/api/v1/costs/simulate",
            json={
                "cost_snapshot_id": est_id,
                "healthy_trace_retention_fraction": "0.20",
                "eligible_log_reduction_fraction": "0.50",
                "candidate_metric_series_reduction_fraction": "0.50",
            },
        )
        assert sim_resp.status_code == 200
        assert sim_resp.json()["baseline_monthly_cost"] == orig_monthly
        assert (
            client.post(
                "/api/v1/costs/simulate",
                json={"healthy_trace_retention_fraction": "1.5"},
            ).status_code
            == 422
        )

        # 5) Update pricing -> historical cost snapshot preserves original pricing snapshot & total
        upd_spec = dict(p_data["spec"])
        upd_spec["pricing_version"] = "2.0.0"
        upd_spec["metric_price_per_active_series_month"] = "0.9900"
        upd_resp = client.put("/api/v1/pricing", json={"spec": upd_spec, "activate": True})
        assert upd_resp.status_code == 200
        assert upd_resp.json()["snapshot_id"] != orig_snap_id

        hist_resp = client.get(f"/api/v1/costs/estimates/{est_id}").json()
        assert hist_resp["pricing_snapshot_id"] == orig_snap_id
        assert hist_resp["monthly_total_cost"] == orig_monthly

        # 6) OpenAPI schema includes new endpoints
        paths = client.get("/openapi.json").json()["paths"]
        assert "/api/v1/pricing" in paths
        assert "/api/v1/costs/estimates" in paths
        assert "/api/v1/costs/simulate" in paths
