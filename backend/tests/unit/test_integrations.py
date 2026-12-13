"""Unit tests for Prometheus, Loki, Tempo, Grafana, Collector clients, and cache."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from app.core.cache import BoundedTTLCache
from app.core.config import Settings
from app.core.exceptions import (
    BackendConnectionError,
    BackendTimeoutError,
    InvalidExternalResponseError,
    InvalidQueryError,
    NotFoundError,
    ResponseTooLargeError,
)
from app.integrations.base_client import BaseIntegrationClient
from app.integrations.collector_client import CollectorClient
from app.integrations.grafana_client import GrafanaClient
from app.integrations.loki_client import LokiClient, build_logql_selector
from app.integrations.prometheus_client import PrometheusClient, build_selector, safe_float
from app.integrations.tempo_client import TempoClient
from app.services.telemetry_service import resolve_time_window


async def test_base_client_retries_and_error_handling() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if request.url.path == "/flaky" and attempts < 2:
            return httpx.Response(503, text="busy")
        if request.url.path == "/bad-json":
            return httpx.Response(200, text="not-json")
        if request.url.path == "/bad-query":
            return httpx.Response(400, text="bad")
        if request.url.path == "/too-big":
            return httpx.Response(200, content=b"x" * 200)
        if request.url.path == "/timeout":
            raise httpx.ReadTimeout("timed out")
        if request.url.path == "/conn-err":
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"ok": True})

    client = BaseIntegrationClient(
        backend_name="test",
        base_url="http://127.0.0.1:9090",
        max_retries=1,
        retry_backoff_seconds=0.0,
        max_response_bytes=100,
        transport=httpx.MockTransport(handler),
    )
    try:
        payload, _ = await client.get_json("/flaky")
        assert payload == {"ok": True}
        assert attempts == 2

        with pytest.raises(InvalidExternalResponseError):
            await client.get_json("/bad-json")

        with pytest.raises(InvalidQueryError):
            await client.get_json("/bad-query")

        with pytest.raises(ResponseTooLargeError):
            await client.get_json("/too-big")

        with pytest.raises(BackendTimeoutError):
            await client.get_json("/timeout")

        with pytest.raises(BackendConnectionError):
            await client.get_json("/conn-err")
    finally:
        await client.aclose()


async def test_prometheus_client_parsing_and_safety() -> None:
    assert safe_float("NaN") is None
    assert safe_float("+Inf") is None
    assert safe_float("12.5") == 12.5

    with pytest.raises(InvalidQueryError):
        build_selector("bad metric!")
    with pytest.raises(InvalidQueryError):
        build_selector("up", {"bad-label": "1"})
    sel = build_selector("demo_http_requests_total", {"service_name": 'a"b'})
    assert sel == 'demo_http_requests_total{service_name="a\\"b"}'

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/-/ready":
            return httpx.Response(200, text="Prometheus Server is Ready.")
        if request.url.path == "/api/v1/query":
            q = request.url.params["query"]
            if "matrix_test" in q:
                return httpx.Response(
                    200,
                    json={
                        "status": "success",
                        "data": {
                            "resultType": "matrix",
                            "result": [
                                {
                                    "metric": {"service_name": "api-gateway"},
                                    "values": [[1700000000, "10"], [1700000015, "NaN"]],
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
                                "metric": {"service_name": "api-gateway"},
                                "value": [1700000000, "3.5"],
                            }
                        ],
                    },
                },
            )
        return httpx.Response(200, json={"status": "success", "data": []})

    prom = PrometheusClient(
        base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(handler)
    )
    try:
        ok, _, _ = await prom.check_health()
        assert ok is True
        vec = await prom.query_instant("demo_http_requests_total")
        assert vec["result_type"] == "vector"
        assert vec["series"][0]["samples"][0]["value"] == 3.5
        mat = await prom.query_instant("matrix_test")
        assert mat["series"][0]["samples"][1]["value"] is None
    finally:
        await prom.aclose()


async def test_loki_client_normalisation_and_safety() -> None:
    with pytest.raises(InvalidQueryError):
        build_logql_selector(trace_id="not-hex!")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ready":
            return httpx.Response(200, text="ready")
        if request.url.path == "/loki/api/v1/query_range":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "streams",
                        "result": [
                            {
                                "stream": {
                                    "service_name": "payment-service",
                                    "service_namespace": "signalsense-demo",
                                    "severity_text": "ERROR",
                                    "trace_id": "a" * 32,
                                },
                                "values": [["1796893500000000000", "payment_technical_failure"]],
                            }
                        ],
                    },
                },
            )
        return httpx.Response(200, json={"status": "success", "data": {"result": []}})

    loki = LokiClient(base_url="http://127.0.0.1:3100", transport=httpx.MockTransport(handler))
    try:
        now = datetime.now(UTC)
        res = await loki.query_logs(
            start=now - timedelta(minutes=5),
            end=now,
            service_namespace="signalsense-demo",
        )
        assert res["stream_count"] == 1
        assert res["records"][0]["service_name"] == "payment-service"
        assert res["records"][0]["severity"] == "ERROR"
        assert res["records"][0]["trace_id"] == "a" * 32
    finally:
        await loki.aclose()


async def test_tempo_grafana_and_collector_clients() -> None:
    trace_id = "b" * 32

    def tempo_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ready":
            return httpx.Response(200, text="ready")
        if request.url.path == "/api/search":
            return httpx.Response(
                200,
                json={
                    "traces": [
                        {
                            "traceID": trace_id,
                            "rootServiceName": "api-gateway",
                            "rootTraceName": "POST /api/v1/checkout",
                            "startTimeUnixNano": "1796892853953045420",
                            "durationMs": 42,
                        }
                    ]
                },
            )
        if request.url.path == f"/api/traces/{trace_id}":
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
                                            "endTimeUnixNano": "1796892853995000000",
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

    tempo = TempoClient(
        base_url="http://127.0.0.1:3200", transport=httpx.MockTransport(tempo_handler)
    )
    try:
        detail = await tempo.get_trace(trace_id)
        assert detail["span_count"] == 1
        assert detail["services"] == ["api-gateway"]
        assert detail["spans"][0]["duration_ms"] == 42.0
        with pytest.raises(NotFoundError):
            await tempo.get_trace("c" * 32)
        with pytest.raises(InvalidQueryError):
            await tempo.get_trace("invalid!")
    finally:
        await tempo.aclose()

    def grafana_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/health":
            return httpx.Response(200, json={"database": "ok"})
        if request.url.path == "/api/datasources/uid/signalsense-tempo/health":
            return httpx.Response(404, json={"message": "Method not implemented"})
        return httpx.Response(200, json=[])

    grafana = GrafanaClient(
        base_url="http://127.0.0.1:3000",
        username="admin",
        password="pw",
        transport=httpx.MockTransport(grafana_handler),
    )
    try:
        ds_health = await grafana.check_datasource_health("signalsense-tempo")
        assert ds_health["status"] == "unsupported_health_endpoint"
        assert trace_id in grafana.build_trace_explore_url(trace_id)
    finally:
        await grafana.aclose()

    def prom_for_col(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/targets":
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
        q = request.url.params.get("query", "")
        if "send_failed" in q:
            return httpx.Response(
                200, json={"status": "success", "data": {"resultType": "vector", "result": []}}
            )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [{"metric": {}, "value": [1700000000, "10"]}],
                },
            },
        )

    def col_health(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "Server available"})

    prom = PrometheusClient(
        base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(prom_for_col)
    )
    col = CollectorClient(
        health_url="http://127.0.0.1:13133",
        prometheus_client=prom,
        transport=httpx.MockTransport(col_health),
    )
    try:
        stats = await col.get_operational_stats()
        assert stats["healthy"] is True
        assert stats["metrics"]["accepted_spans"] == 10.0
        assert stats["metrics"]["exporter_send_failed_spans"] is None
        assert len(stats["warnings"]) == 1
    finally:
        await col.aclose()
        await prom.aclose()


def test_cache_and_time_window_validation() -> None:
    cache: BoundedTTLCache[str] = BoundedTTLCache(max_entries=2, default_ttl_seconds=60.0)
    cache.set("k1", "v1", stored_at_utc="2026-01-01T00:00:00Z")
    cache.set("k2", "v2", stored_at_utc="2026-01-01T00:00:00Z")
    cache.set("k3", "v3", stored_at_utc="2026-01-01T00:00:00Z")
    assert len(cache) == 2
    assert cache.get("k1")[0] is None
    assert cache.get("k3")[0] == "v3"

    settings = Settings(_env_file=None)
    s, e, step = resolve_time_window(window="15m", settings=settings)
    assert (e - s).total_seconds() == 900
    assert step == 15

    with pytest.raises(InvalidQueryError):
        resolve_time_window(window="99d", settings=settings)
    with pytest.raises(InvalidQueryError):
        resolve_time_window(start=e, end=s, settings=settings)
