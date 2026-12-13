"""Unit tests for unified service discovery, partial failures, and overview aggregation."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from app.core.cache import BoundedTTLCache
from app.core.config import Settings
from app.core.exceptions import BackendUnavailableError
from app.integrations.collector_client import CollectorClient
from app.integrations.grafana_client import GrafanaClient
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient
from app.integrations.tempo_client import TempoClient
from app.services.dashboard_service import DashboardService
from app.services.inventory_service import InventoryService
from app.services.telemetry_service import TelemetryService


async def test_inventory_merges_signals_and_handles_partial_failure() -> None:
    settings = Settings(_env_file=None, integration_max_retries=0)

    def prom_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/series":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": [
                        {"service_name": "custom-svc", "service_namespace": "custom-ns"},
                        {"service_name": "custom-svc", "service_namespace": "other-ns"},
                    ],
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
                                "service_name": "custom-svc",
                                "service_namespace": "custom-ns",
                            },
                            "value": [1700000000, "2.5"],
                        }
                    ],
                },
            },
        )

    def loki_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [
                        {
                            "metric": {
                                "service_name": "custom-svc",
                                "service_namespace": "custom-ns",
                            },
                            "value": [1700000000, "14"],
                        }
                    ],
                },
            },
        )

    def tempo_down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Tempo down")

    prom = PrometheusClient(
        base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(prom_handler)
    )
    loki = LokiClient(base_url="http://127.0.0.1:3100", transport=httpx.MockTransport(loki_handler))
    tempo = TempoClient(base_url="http://127.0.0.1:3200", transport=httpx.MockTransport(tempo_down))
    cache: BoundedTTLCache[object] = BoundedTTLCache()

    inv = InventoryService(settings=settings, prometheus=prom, loki=loki, tempo=tempo, cache=cache)
    now = datetime.now(UTC)
    try:
        res = await inv.list_services(namespace="*", start=now - timedelta(minutes=15), end=now)
        assert res.partial_data is True
        assert any("Tempo" in w for w in res.metadata.warnings)
        ids = [s.service_id for s in res.services]
        assert "custom-ns/custom-svc" in ids
        assert "other-ns/custom-svc" in ids
        custom = next(s for s in res.services if s.service_id == "custom-ns/custom-svc")
        assert custom.metrics_available is True
        assert custom.logs_available is True
        assert custom.traces_available is False
        assert custom.log_count_window == 14.0
    finally:
        await prom.aclose()
        await loki.aclose()
        await tempo.aclose()


async def test_overview_raises_503_when_all_core_backends_down() -> None:
    settings = Settings(_env_file=None, integration_max_retries=0)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable")

    tr = httpx.MockTransport(down)
    prom = PrometheusClient(base_url="http://127.0.0.1:9090", transport=tr, max_retries=0)
    loki = LokiClient(base_url="http://127.0.0.1:3100", transport=tr, max_retries=0)
    tempo = TempoClient(base_url="http://127.0.0.1:3200", transport=tr, max_retries=0)
    graf = GrafanaClient(base_url="http://127.0.0.1:3000", transport=tr, max_retries=0)
    col = CollectorClient(
        health_url="http://127.0.0.1:13133", prometheus_client=prom, transport=tr, max_retries=0
    )
    cache: BoundedTTLCache[object] = BoundedTTLCache()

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
    now = datetime.now(UTC)
    try:
        with pytest.raises(BackendUnavailableError):
            await dash.get_overview(start=now - timedelta(minutes=15), end=now)
    finally:
        for c in (prom, loki, tempo, graf, col):
            await c.aclose()


async def test_tempo_placeholder_service_names_excluded() -> None:
    settings = Settings(_env_file=None, integration_max_retries=0)

    def empty_prom(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/series":
            return httpx.Response(200, json={"status": "success", "data": []})
        return httpx.Response(
            200, json={"status": "success", "data": {"resultType": "vector", "result": []}}
        )

    def empty_loki(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/values"):
            return httpx.Response(200, json={"status": "success", "data": []})
        return httpx.Response(
            200, json={"status": "success", "data": {"resultType": "vector", "result": []}}
        )

    def tempo_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/search":
            return httpx.Response(
                200,
                json={
                    "traces": [
                        {"traceID": "a" * 32, "rootServiceName": "<root span not yet received>"},
                        {"traceID": "b" * 32, "rootServiceName": "unknown"},
                        {"traceID": "c" * 32, "rootServiceName": "billing-api"},
                    ]
                },
            )
        if request.url.path == "/api/v2/search/tag/resource.service.name/values":
            return httpx.Response(
                200,
                json={
                    "tagValues": [
                        {"value": "<root span not yet received>"},
                        {"value": "billing-api"},
                        {"value": "payment-worker"},
                    ]
                },
            )
        return httpx.Response(404)

    prom = PrometheusClient(
        base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(empty_prom)
    )
    loki = LokiClient(base_url="http://127.0.0.1:3100", transport=httpx.MockTransport(empty_loki))
    tempo = TempoClient(
        base_url="http://127.0.0.1:3200", transport=httpx.MockTransport(tempo_handler)
    )
    cache: BoundedTTLCache[object] = BoundedTTLCache()
    inv = InventoryService(settings=settings, prometheus=prom, loki=loki, tempo=tempo, cache=cache)
    now = datetime.now(UTC)
    try:
        res = await inv.list_services(
            namespace="custom-ns", start=now - timedelta(minutes=15), end=now
        )
        names = [s.service_name for s in res.services]
        assert names == ["billing-api", "payment-worker"]
        assert any("placeholder" in w.lower() for w in res.metadata.warnings)
    finally:
        await prom.aclose()
        await loki.aclose()
        await tempo.aclose()
