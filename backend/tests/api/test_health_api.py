"""API tests for foundational health, readiness, version, OpenAPI, and CORS endpoints."""

from collections.abc import Callable

import pytest
from app.core.middleware import REQUEST_ID_HEADER
from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_root_endpoint_returns_200(client: TestClient) -> None:
    """1. Root endpoint returns HTTP 200 with non-sensitive API metadata."""
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert data["name"] == "SignalSense AI"
    assert data["version"] == "0.1.0"
    assert data["api_prefix"] == "/api/v1"
    assert data["docs_url"] == "/docs"
    assert data["redoc_url"] == "/redoc"
    assert data["openapi_url"] == "/openapi.json"
    assert REQUEST_ID_HEADER in response.headers


def test_liveness_endpoint_returns_200(client: TestClient) -> None:
    """2. Liveness endpoint returns HTTP 200 with service metadata and UTC timestamp."""
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["service"] == "SignalSense AI API"
    assert data["version"] == "0.1.0"
    assert data["timestamp"]


def test_readiness_returns_200_when_database_available(client: TestClient) -> None:
    """3. Readiness endpoint returns HTTP 200 when SQLite connectivity succeeds."""
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ready"
    assert data["checks"]["application"]["status"] == "healthy"
    assert data["checks"]["database"]["status"] == "healthy"


def test_readiness_returns_503_and_liveness_200_when_database_unavailable(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """4 & 5. Readiness returns 503 while liveness remains 200 if DB is unavailable."""
    monkeypatch.setattr(
        "app.api.v1.endpoints.health.check_database_connectivity",
        lambda _engine: (False, "Database is temporarily unavailable."),
    )

    ready_resp = client.get("/api/v1/health/ready")
    assert ready_resp.status_code == 503
    ready_data = ready_resp.json()
    assert ready_data["status"] == "not_ready"
    assert ready_data["checks"]["database"]["status"] == "unavailable"
    assert ready_data["checks"]["database"]["detail"] == "Database is temporarily unavailable."

    live_resp = client.get("/api/v1/health")
    assert live_resp.status_code == 200
    assert live_resp.json()["status"] == "healthy"


def test_dependency_status_does_not_falsely_report_observability_healthy(
    app_factory: Callable[..., FastAPI],
) -> None:
    """6. Dependency status distinguishes healthy DB from unavailable/unconfigured observability."""
    custom_app = app_factory(
        prometheus_url="http://127.0.0.1:19999",
        loki_url="",
        tempo_url="http://127.0.0.1:19998",
        grafana_url="",
        otel_collector_health_url="",
        integration_max_retries=0,
        integration_connect_timeout_seconds=0.2,
        integration_read_timeout_seconds=0.2,
    )
    with TestClient(custom_app) as custom_client:
        response = custom_client.get("/api/v1/health/dependencies")
        assert response.status_code == 200
        deps = response.json()["dependencies"]
        assert deps["database"]["status"] == "healthy"
        assert deps["prometheus"]["status"] == "unavailable"
        assert deps["loki"]["status"] == "not_configured"
        assert deps["tempo"]["status"] == "unavailable"
        assert deps["grafana"]["status"] == "not_configured"
        assert deps["otel_collector"]["status"] == "not_configured"
        for obs_name in ("prometheus", "loki", "tempo", "grafana", "otel_collector"):
            assert deps[obs_name]["status"] != "healthy"


def test_version_endpoint_returns_configured_metadata(client: TestClient) -> None:
    """7. Version endpoint returns configured application and API version metadata."""
    response = client.get("/api/v1/version")
    assert response.status_code == 200
    assert response.json() == {
        "name": "SignalSense AI",
        "version": "0.1.0",
        "api_version": "v1",
    }


def test_openapi_swagger_and_redoc_accessible(client: TestClient) -> None:
    """8, 9, 10. OpenAPI schema is valid and Swagger UI & ReDoc return HTTP 200."""
    schema_resp = client.get("/openapi.json")
    assert schema_resp.status_code == 200
    schema = schema_resp.json()
    assert schema["info"]["title"] == "SignalSense AI API"
    paths = set(schema["paths"].keys())
    assert {
        "/",
        "/api/v1/health",
        "/api/v1/health/ready",
        "/api/v1/health/dependencies",
        "/api/v1/version",
    }.issubset(paths)

    docs_resp = client.get("/docs")
    assert docs_resp.status_code == 200

    redoc_resp = client.get("/redoc")
    assert redoc_resp.status_code == 200


def test_cors_allowed_and_disallowed_origins(client: TestClient) -> None:
    """11 & 12. Allowed origins receive CORS headers; disallowed origins do not."""
    allowed = client.get(
        "/api/v1/health",
        headers={"Origin": "http://localhost:5173"},
    )
    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert REQUEST_ID_HEADER in (allowed.headers.get("access-control-expose-headers") or "")

    disallowed = client.get(
        "/api/v1/health",
        headers={"Origin": "http://evil.example.com"},
    )
    assert disallowed.status_code == 200
    assert "access-control-allow-origin" not in disallowed.headers


def test_prometheus_metrics_endpoint_and_dashboard_discovery(client: TestClient) -> None:
    """13 & 14. /metrics exposes Prometheus text and /api/v1/dashboards lists 6 dashboards."""
    client.get("/api/v1/health")
    m_resp = client.get("/metrics")
    assert m_resp.status_code == 200
    assert "text/plain" in m_resp.headers["content-type"]
    body = m_resp.text
    assert "signalsense_backend_up 1.0" in body
    assert "signalsense_api_requests_total" in body

    d_resp = client.get("/api/v1/dashboards")
    assert d_resp.status_code == 200
    d_data = d_resp.json()
    assert d_data["total"] == 6
    assert len(d_data["dashboards"]) == 6
    uids = {item["uid"] for item in d_data["dashboards"]}
    assert uids == {
        "signalsense-infra-overview",
        "signalsense-telemetry-overview",
        "signalsense-cost-intelligence",
        "signalsense-cardinality-analysis",
        "signalsense-incident-monitoring",
        "signalsense-optimisation-results",
    }
