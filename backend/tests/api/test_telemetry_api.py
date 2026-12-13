"""FastAPI API tests for all observability, inventory, and telemetry endpoints."""

from collections.abc import Callable

import httpx
from app.core.cache import BoundedTTLCache
from app.integrations.collector_client import CollectorClient
from app.integrations.grafana_client import GrafanaClient
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient
from app.integrations.tempo_client import TempoClient
from app.services.dashboard_service import DashboardService
from app.services.inventory_service import InventoryService
from app.services.telemetry_service import TelemetryService
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _wire_mock_backends(app: FastAPI, *, tempo_down: bool = False) -> None:
    trace_id = "d" * 32

    def prom_h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/-/ready":
            return httpx.Response(200, text="Prometheus Server is Ready.")
        if req.url.path == "/api/v1/labels":
            return httpx.Response(
                200, json={"status": "success", "data": ["service_name", "service_namespace"]}
            )
        if req.url.path == "/api/v1/label/service_name/values":
            return httpx.Response(200, json={"status": "success", "data": ["api-gateway"]})
        if req.url.path == "/api/v1/series":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": [
                        {"service_name": "api-gateway", "service_namespace": "signalsense-demo"}
                    ],
                },
            )
        if req.url.path == "/api/v1/metadata":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {"demo_http_requests_total": [{"type": "counter"}]},
                },
            )
        if req.url.path == "/api/v1/targets":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "activeTargets": [
                            {
                                "labels": {"job": "otel-collector-internal"},
                                "health": "up",
                                "scrapeUrl": "http://otel-collector:8888/metrics",
                            }
                        ]
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [
                        {
                            "metric": {
                                "service_name": "api-gateway",
                                "service_namespace": "signalsense-demo",
                            },
                            "value": [1700000000, "4.0"],
                        }
                    ],
                },
            },
        )

    def loki_h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/ready":
            return httpx.Response(200, text="ready")
        if req.url.path == "/loki/api/v1/query_range":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "streams",
                        "result": [
                            {
                                "stream": {
                                    "service_name": "api-gateway",
                                    "service_namespace": "signalsense-demo",
                                },
                                "values": [["1796893500000000000", "checkout_completed"]],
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
                    "resultType": "vector",
                    "result": [
                        {
                            "metric": {
                                "service_name": "api-gateway",
                                "service_namespace": "signalsense-demo",
                            },
                            "value": [1700000000, "12"],
                        }
                    ],
                },
            },
        )

    def tempo_h(req: httpx.Request) -> httpx.Response:
        if tempo_down:
            raise httpx.ConnectError("Tempo unavailable")
        if req.url.path == "/ready":
            return httpx.Response(200, text="ready")
        if req.url.path == "/api/search":
            return httpx.Response(
                200,
                json={
                    "traces": [
                        {
                            "traceID": trace_id,
                            "rootServiceName": "api-gateway",
                            "rootTraceName": "POST /api/v1/checkout",
                            "startTimeUnixNano": "1796892853953045420",
                            "durationMs": 20,
                        }
                    ]
                },
            )
        if req.url.path == "/api/v2/search/tag/resource.service.name/values":
            return httpx.Response(200, json={"tagValues": [{"value": "api-gateway"}]})
        if req.url.path == f"/api/traces/{trace_id}":
            return httpx.Response(
                200,
                json={
                    "batches": [
                        {
                            "resource": {
                                "attributes": [
                                    {"key": "service.name", "value": {"stringValue": "api-gateway"}}
                                ]
                            },
                            "scopeSpans": [
                                {
                                    "spans": [
                                        {
                                            "traceId": trace_id,
                                            "spanId": "1111222233334444",
                                            "name": "POST /api/v1/checkout",
                                            "kind": "SPAN_KIND_SERVER",
                                            "startTimeUnixNano": "1796892853953000000",
                                            "endTimeUnixNano": "1796892853973000000",
                                            "status": {"code": "STATUS_CODE_OK"},
                                        }
                                    ]
                                }
                            ],
                        }
                    ]
                },
            )
        return httpx.Response(404, text="not found")

    def graf_h(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"database": "ok"})

    def col_h(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "Server available"})

    settings = app.state.settings
    prom = PrometheusClient(
        base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(prom_h), max_retries=0
    )
    loki = LokiClient(
        base_url="http://127.0.0.1:3100", transport=httpx.MockTransport(loki_h), max_retries=0
    )
    tempo = TempoClient(
        base_url="http://127.0.0.1:3200", transport=httpx.MockTransport(tempo_h), max_retries=0
    )
    graf = GrafanaClient(
        base_url="http://127.0.0.1:3000", transport=httpx.MockTransport(graf_h), max_retries=0
    )
    col = CollectorClient(
        health_url="http://127.0.0.1:13133",
        prometheus_client=prom,
        transport=httpx.MockTransport(col_h),
        max_retries=0,
    )
    cache = BoundedTTLCache()
    inv = InventoryService(settings=settings, prometheus=prom, loki=loki, tempo=tempo, cache=cache)
    tel = TelemetryService(
        settings=settings,
        prometheus=prom,
        loki=loki,
        tempo=tempo,
        grafana=graf,
        collector=col,
        cache=cache,
    )
    dash = DashboardService(
        settings=settings,
        prometheus=prom,
        loki=loki,
        telemetry_service=tel,
        inventory_service=inv,
        cache=cache,
    )

    app.state.prometheus_client = prom
    app.state.loki_client = loki
    app.state.tempo_client = tempo
    app.state.grafana_client = graf
    app.state.collector_client = col
    app.state.inventory_service = inv
    app.state.telemetry_service = tel
    app.state.dashboard_service = dash


def test_all_telemetry_endpoints_happy_path_and_errors(app_factory: Callable[..., FastAPI]) -> None:
    app = app_factory()
    with TestClient(app) as client:
        _wire_mock_backends(app)

        assert client.get("/api/v1/overview").status_code == 200
        assert client.get("/api/v1/overview").json()["metadata"]["cached"] is True
        assert client.get("/api/v1/services").status_code == 200
        assert client.get("/api/v1/services/signalsense-demo/api-gateway").status_code == 200
        assert client.get("/api/v1/services/missing-svc").status_code == 404
        assert client.get("/api/v1/telemetry/metrics").status_code == 200
        assert client.get("/api/v1/telemetry/metrics/metadata").status_code == 200
        assert (
            client.get(
                "/api/v1/telemetry/metrics/series?metric_name=demo_http_requests_total"
            ).status_code
            == 200
        )
        assert (
            client.get("/api/v1/telemetry/metrics/labels?label_name=service_name").status_code
            == 200
        )
        assert client.get("/api/v1/telemetry/logs").status_code == 200
        assert client.get("/api/v1/telemetry/logs/summary").status_code == 200
        assert client.get("/api/v1/telemetry/traces").status_code == 200
        assert client.get(f"/api/v1/telemetry/traces/{'d' * 32}").status_code == 200
        assert client.get("/api/v1/telemetry/collector").status_code == 200
        assert client.get("/api/v1/telemetry/sources").status_code == 200

        # Invalid window / trace_id return structured 400
        assert client.get("/api/v1/overview?window=invalid").status_code == 400
        assert client.get("/api/v1/telemetry/traces/not-hex!").status_code == 400


def test_partial_availability_when_tempo_down(app_factory: Callable[..., FastAPI]) -> None:
    app = app_factory()
    with TestClient(app) as client:
        _wire_mock_backends(app, tempo_down=True)
        ov = client.get("/api/v1/overview?use_cache=false")
        assert ov.status_code == 200
        body = ov.json()
        assert body["partial_data"] is True
        assert body["services_with_metrics"] == 1
        assert body["services_with_traces"] == 0
        sources = {s["name"]: s["status"] for s in body["sources"]}
        assert sources["prometheus"] == "healthy"
        assert sources["tempo"] == "unavailable"
