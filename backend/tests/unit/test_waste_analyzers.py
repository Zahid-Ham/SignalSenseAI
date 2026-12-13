"""Unit tests for CardinalityAnalyzer, LogPatternAnalyzer, TraceWasteAnalyzer, and WasteAnalyzer."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient
from app.integrations.tempo_client import TempoClient
from app.intelligence.waste_detection.cardinality_analyzer import CardinalityAnalyzer
from app.intelligence.waste_detection.log_normalizer import (
    compute_template_id,
    normalise_log_message,
)
from app.intelligence.waste_detection.log_pattern_analyzer import LogPatternAnalyzer
from app.intelligence.waste_detection.thresholds import WasteDetectionThresholds
from app.intelligence.waste_detection.trace_fingerprint import inspect_trace_structure
from app.intelligence.waste_detection.trace_waste_analyzer import TraceWasteAnalyzer
from app.intelligence.waste_detection.waste_analyzer import WasteAnalyzer


async def test_cardinality_analyzer_detects_unbounded_and_protects_histogram_le() -> None:
    series_data = [
        {
            "__name__": "demo_noise_high_cardinality_events_total",
            "service_namespace": "demo",
            "service_name": "api-gateway",
            "operation": "checkout",
            "synthetic_session_id": f"sess-{i:04d}",
        }
        for i in range(15)
    ] + [
        {
            "__name__": "demo_http_request_duration_ms_milliseconds_bucket",
            "service_namespace": "demo",
            "service_name": "api-gateway",
            "le": str(b),
        }
        for b in [5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, "+Inf"]
    ]

    def prom_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/series":
            return httpx.Response(200, json={"status": "success", "data": series_data})
        return httpx.Response(404)

    prom = PrometheusClient(
        base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(prom_handler)
    )
    thresholds = WasteDetectionThresholds(
        metric_min_series_for_cardinality=5,
        label_distinct_values_threshold=10,
        label_uniqueness_ratio_threshold=0.5,
    )
    analyzer = CardinalityAnalyzer(prometheus=prom, thresholds=thresholds)
    now = datetime.now(UTC)
    try:
        res1 = await analyzer.analyze(
            start=now - timedelta(minutes=15), end=now, service_namespace="demo"
        )
        res2 = await analyzer.analyze(
            start=now - timedelta(minutes=15), end=now, service_namespace="demo"
        )
        assert res1.available is True
        assert [f.finding_key for f in res1.findings] == [f.finding_key for f in res2.findings]

        unbounded = next(
            f for f in res1.findings if f.finding_category == "potentially_unbounded_dimension"
        )
        assert unbounded.protection_status == "eligible_for_review"
        assert unbounded.observed_measurements["distinct_label_values"] == 15
        assert unbounded.observed_measurements["projected_series_count_without_label"] == 1
        assert unbounded.observed_measurements["potential_series_reduction"] == 14
        assert "sess-0001" not in unbounded.explanation

        le_protected = next(
            f for f in res1.findings if f.finding_category == "protected_high_cardinality_dimension"
        )
        assert le_protected.protection_status == "protected"
        assert le_protected.target_identifier.endswith("{le}")
    finally:
        await prom.aclose()


def test_log_normaliser_preserves_status_and_separates_services() -> None:
    msg1 = (
        "2026-12-10T09:00:01Z req-abc12345 trace=0123456789abcdef0123456789abcdef "
        "checkout status=200 duration_ms=42"
    )
    msg2 = (
        "2026-12-10T09:00:05Z req-xyz99999 trace=fedcba9876543210fedcba9876543210 "
        "checkout status=502 duration_ms=810"
    )
    t1 = normalise_log_message(msg1)
    t2 = normalise_log_message(msg2)
    assert "<TIMESTAMP>" in t1
    assert "<ID>" in t1
    assert "<TRACE_ID>" in t1
    assert "status=200" in t1
    assert "status=502" in t2
    assert t1 != t2

    id_a = compute_template_id(service_id="ns/svc-a", severity="INFO", template=t1)
    id_b = compute_template_id(service_id="ns/svc-b", severity="INFO", template=t1)
    assert id_a != id_b


async def test_log_pattern_analyzer_protects_errors_and_flags_repetitive_info() -> None:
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
                                "metric": {"service_name": "api-gateway", "severity_text": "INFO"},
                                "value": [1700000000, "10"],
                            },
                            {
                                "metric": {
                                    "service_name": "payment-service",
                                    "severity_text": "ERROR",
                                },
                                "value": [1700000000, "5"],
                            },
                        ],
                    },
                },
            )
        if request.url.path == "/loki/api/v1/query_range":
            info_vals = [
                [
                    str(1700000000_000_000_000 + i * 1_000_000),
                    (
                        "demo_noise_repetitive_log operation=checkout "
                        f"step=routine_heartbeat seq={i}/5"
                    ),
                ]
                for i in range(1, 7)
            ]
            err_vals = [
                [
                    str(1700000010_000_000_000 + i * 1_000_000),
                    f"payment gateway timeout correlation_id=sim-42-0000{i} status=502",
                ]
                for i in range(1, 5)
            ]
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "streams",
                        "result": [
                            {
                                "stream": {
                                    "service_namespace": "demo",
                                    "service_name": "api-gateway",
                                    "severity_text": "INFO",
                                    "operation": "checkout",
                                    "outcome": "routine_ok",
                                    "noise_type": "repetitive_log",
                                },
                                "values": info_vals,
                            },
                            {
                                "stream": {
                                    "service_namespace": "demo",
                                    "service_name": "payment-service",
                                    "severity_text": "ERROR",
                                    "operation": "authorize",
                                    "outcome": "technical_failure",
                                },
                                "values": err_vals,
                            },
                        ],
                    },
                },
            )
        return httpx.Response(404)

    loki = LokiClient(base_url="http://127.0.0.1:3100", transport=httpx.MockTransport(loki_handler))
    analyzer = LogPatternAnalyzer(
        loki=loki,
        thresholds=WasteDetectionThresholds(log_min_sample_size=5, log_min_group_occurrences=3),
    )
    now = datetime.now(UTC)
    try:
        res = await analyzer.analyze(
            start=now - timedelta(minutes=15), end=now, service_namespace="demo"
        )
        assert res.available is True
        noise = next(f for f in res.findings if f.finding_category == "explicit_demo_noise_log")
        assert noise.protection_status == "eligible_for_review"
        assert noise.observed_measurements["group_occurrences_in_sample"] == 6

        err = next(
            f for f in res.findings if f.finding_category == "protected_repetitive_diagnostic_log"
        )
        assert err.protection_status == "protected"
        assert err.diagnostic_risk == "high"
    finally:
        await loki.aclose()


def test_trace_fingerprint_order_independent_and_detects_incomplete() -> None:
    spans_a = [
        {
            "span_id": "s1",
            "parent_span_id": None,
            "service_name": "gw",
            "name": "POST /checkout",
            "kind": "SERVER",
        },
        {
            "span_id": "s2",
            "parent_span_id": "s1",
            "service_name": "ord",
            "name": "GET /orders/ord-123",
            "kind": "CLIENT",
        },
    ]
    spans_b = [
        {
            "span_id": "x2",
            "parent_span_id": "x1",
            "service_name": "ord",
            "name": "GET /orders/ord-999",
            "kind": "CLIENT",
        },
        {
            "span_id": "x1",
            "parent_span_id": None,
            "service_name": "gw",
            "name": "POST /checkout",
            "kind": "SERVER",
        },
    ]
    st_a = inspect_trace_structure(spans_a)
    st_b = inspect_trace_structure(spans_b)
    assert st_a["is_complete"] is True
    assert st_a["fingerprint"] == st_b["fingerprint"]

    incomplete = inspect_trace_structure(
        [
            {
                "span_id": "s2",
                "parent_span_id": "missing",
                "service_name": "ord",
                "name": "op",
                "kind": "INTERNAL",
            }
        ]
    )
    assert incomplete["is_complete"] is False
    assert len(incomplete["incomplete_reasons"]) >= 1

    external_caller = inspect_trace_structure(
        [
            {
                "span_id": "gw1",
                "parent_span_id": "sim_span",
                "service_name": "api-gateway",
                "name": "POST /api/v1/checkout",
                "kind": "SPAN_KIND_SERVER",
            },
            {
                "span_id": "us1",
                "parent_span_id": "gw1",
                "service_name": "user-service",
                "name": "GET /users/{id}",
                "kind": "SPAN_KIND_CLIENT",
            },
        ]
    )
    assert external_caller["is_complete"] is True
    assert external_caller["root_service"] == "api-gateway"


async def test_trace_waste_analyzer_protects_slow_and_error_and_groups_healthy() -> None:
    def _otlp_trace(svc: str, dur_ms: int, status_code: str, http_code: int) -> dict:
        end_ns = 1_700_000_000_000_000_000 + dur_ms * 1_000_000
        return {
            "batches": [
                {
                    "resource": {
                        "attributes": [{"key": "service.name", "value": {"stringValue": svc}}]
                    },
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": "a" * 32,
                                    "spanId": "1" * 16,
                                    "name": "POST /api/v1/checkout",
                                    "kind": "SPAN_KIND_SERVER",
                                    "startTimeUnixNano": "1700000000000000000",
                                    "endTimeUnixNano": str(end_ns),
                                    "status": {"code": status_code},
                                    "attributes": [
                                        {
                                            "key": "http.response.status_code",
                                            "value": {"intValue": str(http_code)},
                                        }
                                    ],
                                }
                            ]
                        }
                    ],
                }
            ]
        }

    traces_db = {
        "1" * 32: _otlp_trace("api-gateway", 45, "STATUS_CODE_OK", 201),
        "2" * 32: _otlp_trace("api-gateway", 50, "STATUS_CODE_OK", 201),
        "3" * 32: _otlp_trace("api-gateway", 55, "STATUS_CODE_OK", 201),
        "4" * 32: _otlp_trace("api-gateway", 950, "STATUS_CODE_OK", 201),  # slow!
        "5" * 32: _otlp_trace("api-gateway", 35, "STATUS_CODE_ERROR", 502),  # tech error!
    }

    def tempo_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/search":
            return httpx.Response(
                200,
                json={
                    "traces": [
                        {"traceID": tid, "rootServiceName": "api-gateway"} for tid in traces_db
                    ]
                },
            )
        for tid, body in traces_db.items():
            if request.url.path == f"/api/traces/{tid}":
                return httpx.Response(200, json=body)
        return httpx.Response(404)

    tempo = TempoClient(
        base_url="http://127.0.0.1:3200", transport=httpx.MockTransport(tempo_handler)
    )
    analyzer = TraceWasteAnalyzer(
        tempo=tempo,
        thresholds=WasteDetectionThresholds(
            trace_min_sample_size=4, trace_min_healthy_group_size=3
        ),
    )
    now = datetime.now(UTC)
    try:
        res = await analyzer.analyze(
            start=now - timedelta(minutes=15), end=now, service_namespace="demo"
        )
        assert res.available is True
        assert res.summary_stats["healthy_traces"] == 3
        assert res.summary_stats["protected_traces"] == 2
        healthy_f = next(
            f for f in res.findings if f.finding_category == "repetitive_healthy_trace_group"
        )
        assert healthy_f.protection_status == "eligible_for_review"
        slow_f = next(f for f in res.findings if f.finding_category == "protected_slow_traces")
        assert slow_f.protection_status == "protected"
        err_f = next(
            f for f in res.findings if f.finding_category == "protected_technical_error_traces"
        )
        assert err_f.protection_status == "protected"
    finally:
        await tempo.aclose()


async def test_unified_waste_analyzer_partial_and_failed_handling() -> None:
    def prom_ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "success", "data": []})

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    prom = PrometheusClient(
        base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(prom_ok), max_retries=0
    )
    loki_down = LokiClient(
        base_url="http://127.0.0.1:3100", transport=httpx.MockTransport(down), max_retries=0
    )
    tempo_down = TempoClient(
        base_url="http://127.0.0.1:3200", transport=httpx.MockTransport(down), max_retries=0
    )
    prom_down = PrometheusClient(
        base_url="http://127.0.0.1:9090", transport=httpx.MockTransport(down), max_retries=0
    )

    now = datetime.now(UTC)
    try:
        partial_engine = WasteAnalyzer(prometheus=prom, loki=loki_down, tempo=tempo_down)
        partial_res = await partial_engine.analyze(
            start=now - timedelta(minutes=15), end=now, service_namespace="demo"
        )
        assert partial_res.status == "partial"
        assert partial_res.source_availability == {
            "metrics": "available",
            "logs": "unavailable",
            "traces": "unavailable",
        }

        failed_engine = WasteAnalyzer(prometheus=prom_down, loki=loki_down, tempo=tempo_down)
        failed_res = await failed_engine.analyze(
            start=now - timedelta(minutes=15), end=now, service_namespace="demo"
        )
        assert failed_res.status == "failed"
        assert failed_res.error_message is not None
    finally:
        await asyncio.gather(
            prom.aclose(), loki_down.aclose(), tempo_down.aclose(), prom_down.aclose()
        )
