"""End-to-end OTLP telemetry smoke test for SignalSense AI observability infrastructure.

Sends one explicitly labelled test metric, log, and trace through the OpenTelemetry Collector
and verifies retrieval from Prometheus, Loki, and Tempo via their HTTP APIs.
"""

from __future__ import annotations

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.grpc.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.logs import SeverityNumber, set_logger_provider
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

import sys
import time
import uuid

import httpx

SERVICE_NAME = "signalsense-infra-smoke-test"
OTLP_GRPC_ENDPOINT = "127.0.0.1:4317"
PROMETHEUS_URL = "http://127.0.0.1:9090"
LOKI_URL = "http://127.0.0.1:3100"
TEMPO_URL = "http://127.0.0.1:3200"


def emit_smoke_telemetry(run_id: str) -> str:
    """Emit one test metric, trace span, and correlated log record via OTLP gRPC."""
    resource = Resource.create(
        {
            "service.name": SERVICE_NAME,
            "service.namespace": "signalsense-verification",
            "deployment.environment": "local-smoke-test",
        }
    )

    # Traces
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=OTLP_GRPC_ENDPOINT, insecure=True))
    )
    trace.set_tracer_provider(tracer_provider)
    tracer = trace.get_tracer(__name__)

    # Metrics
    metric_reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=OTLP_GRPC_ENDPOINT, insecure=True),
        export_interval_millis=1000,
    )
    meter_provider = MeterProvider(resource=resource, metric_readers=[metric_reader])
    metrics.set_meter_provider(meter_provider)
    meter = metrics.get_meter(__name__)
    smoke_counter = meter.create_counter(
        name="signalsense_infra_smoke_test",
        description="Infrastructure smoke test counter",
        unit="1",
    )

    # Logs
    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(
        BatchLogRecordProcessor(OTLPLogExporter(endpoint=OTLP_GRPC_ENDPOINT, insecure=True))
    )
    set_logger_provider(logger_provider)
    otel_logger = logger_provider.get_logger(__name__)

    with tracer.start_as_current_span("infra-smoke-test-span") as span:
        span.set_attribute("smoke.run_id", run_id)
        trace_id_hex = format(span.get_span_context().trace_id, "032x")
        smoke_counter.add(1, {"smoke_run_id": run_id})
        otel_logger.emit(
            body=f"SignalSense infrastructure smoke test log run_id={run_id} trace_id={trace_id_hex}",
            severity_text="INFO",
            severity_number=SeverityNumber.INFO,
            attributes={"smoke.run_id": run_id, "trace_id": trace_id_hex},
        )

    tracer_provider.force_flush()
    meter_provider.force_flush()
    logger_provider.force_flush()

    tracer_provider.shutdown()
    meter_provider.shutdown()
    logger_provider.shutdown()
    return trace_id_hex


def poll_prometheus(run_id: str, timeout_s: int = 35) -> dict:
    """Poll Prometheus until the smoke-test counter metric is queryable."""
    deadline = time.monotonic() + timeout_s
    query = f'signalsense_infra_smoke_test_total{{smoke_run_id="{run_id}"}}'
    with httpx.Client(timeout=5.0) as client:
        while time.monotonic() < deadline:
            resp = client.get(f"{PROMETHEUS_URL}/api/v1/query", params={"query": query})
            if resp.status_code == 200:
                data = resp.json().get("data", {}).get("result", [])
                if data:
                    return data[0]
            time.sleep(2)
    raise TimeoutError(f"Prometheus metric not found within {timeout_s}s for run_id={run_id}")


def poll_loki(run_id: str, timeout_s: int = 30) -> dict:
    """Poll Loki until the smoke-test log line is queryable."""
    deadline = time.monotonic() + timeout_s
    query = f'{{service_name="{SERVICE_NAME}"}} |= "{run_id}"'
    with httpx.Client(timeout=5.0) as client:
        while time.monotonic() < deadline:
            now_ns = time.time_ns()
            resp = client.get(
                f"{LOKI_URL}/loki/api/v1/query_range",
                params={
                    "query": query,
                    "start": str(now_ns - 300_000_000_000),
                    "end": str(now_ns + 60_000_000_000),
                    "limit": 10,
                },
            )
            if resp.status_code == 200:
                results = resp.json().get("data", {}).get("result", [])
                if results:
                    return results[0]
            time.sleep(2)
    raise TimeoutError(f"Loki log record not found within {timeout_s}s for run_id={run_id}")


def poll_tempo(trace_id_hex: str, timeout_s: int = 30) -> dict:
    """Poll Tempo until the smoke-test trace is retrievable by trace ID."""
    deadline = time.monotonic() + timeout_s
    with httpx.Client(timeout=5.0) as client:
        while time.monotonic() < deadline:
            resp = client.get(f"{TEMPO_URL}/api/traces/{trace_id_hex}")
            if resp.status_code == 200:
                return resp.json()
            time.sleep(2)
    raise TimeoutError(f"Tempo trace not found within {timeout_s}s for trace_id={trace_id_hex}")


def main() -> int:
    run_id = uuid.uuid4().hex[:12]
    print(f"Emitting OTLP smoke telemetry (run_id={run_id})...")
    trace_id_hex = emit_smoke_telemetry(run_id)
    print(f"Emitted trace_id={trace_id_hex}; polling backends...")

    prom_result = poll_prometheus(run_id)
    print(f"Prometheus OK: metric={prom_result['metric']} value={prom_result['value']}")

    loki_result = poll_loki(run_id)
    print(f"Loki OK: stream={loki_result['stream']} entries={len(loki_result['values'])}")

    tempo_result = poll_tempo(trace_id_hex)
    batches = len(tempo_result.get("batches", []))
    print(f"Tempo OK: trace_id={trace_id_hex} batches={batches}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
