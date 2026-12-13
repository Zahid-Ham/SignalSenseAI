"""Shared OpenTelemetry tracing, metrics, and noise instrumentation for demo services."""

import logging
import threading
import time
from dataclasses import dataclass

from fastapi import FastAPI, Request
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_ON, ParentBased
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from common.config import DemoServiceSettings
from common.logging_config import configure_demo_logging

_HTTPX_INSTRUMENTED = False
_INIT_LOCK = threading.Lock()


@dataclass
class DemoMetrics:
    """OpenTelemetry metric instruments shared across the demo microservices."""

    service_name: str
    http_requests_total: metrics.Counter
    http_request_duration_ms: metrics.Histogram
    http_technical_errors_total: metrics.Counter
    orders_attempted_total: metrics.Counter
    orders_completed_total: metrics.Counter
    orders_failed_total: metrics.Counter
    payments_attempted_total: metrics.Counter
    payments_completed_total: metrics.Counter
    payments_declined_total: metrics.Counter
    payments_technical_failures_total: metrics.Counter
    payment_duration_ms: metrics.Histogram
    user_validations_total: metrics.Counter
    noise_high_cardinality_events_total: metrics.Counter


@dataclass
class TelemetryRuntime:
    """Lifecycle-managed telemetry providers, logger, and metric instruments."""

    settings: DemoServiceSettings
    logger: logging.Logger
    tracer: trace.Tracer
    metrics: DemoMetrics
    tracer_provider: TracerProvider | None = None
    meter_provider: MeterProvider | None = None
    logger_provider: LoggerProvider | None = None
    _high_card_counter: int = 0

    def record_high_cardinality_noise(self, operation: str, hint: str | None = None) -> None:
        """Emit a bounded synthetic high-cardinality metric for waste demonstration."""
        bucket = self._high_card_counter % self.settings.noise_high_cardinality_max_keys
        self._high_card_counter += 1
        synthetic_id = f"{hint or 'sess'}-{bucket:04d}"
        self.metrics.noise_high_cardinality_events_total.add(
            1,
            {
                "operation": operation,
                "synthetic_session_id": synthetic_id,
            },
        )

    def emit_repetitive_logs(self, operation: str, correlation_id: str | None = None) -> None:
        """Emit a bounded number of repetitive low-value logs for waste demonstration."""
        count = self.settings.noise_repetitive_logs_count
        for idx in range(1, count + 1):
            self.logger.info(
                "demo_noise_repetitive_log operation=%s step=routine_heartbeat seq=%d/%d",
                operation,
                idx,
                count,
                extra={
                    "operation": operation,
                    "outcome": "routine_ok",
                    "correlation_id": correlation_id,
                    "noise_type": "repetitive_log",
                },
            )

    def shutdown(self) -> None:
        """Flush and shut down telemetry providers gracefully."""
        for provider in (
            self.tracer_provider,
            self.meter_provider,
            self.logger_provider,
        ):
            if provider is not None:
                try:
                    provider.force_flush(timeout_millis=3000)
                    provider.shutdown()
                except Exception:
                    pass


def _create_metrics(meter: metrics.Meter, service_name: str) -> DemoMetrics:
    return DemoMetrics(
        service_name=service_name,
        http_requests_total=meter.create_counter(
            name="demo_http_requests",
            description="Total HTTP requests handled by demo microservice",
            unit="1",
        ),
        http_request_duration_ms=meter.create_histogram(
            name="demo_http_request_duration_ms",
            description="HTTP request duration in milliseconds",
            unit="ms",
        ),
        http_technical_errors_total=meter.create_counter(
            name="demo_http_technical_errors",
            description="Total technical 5xx HTTP errors",
            unit="1",
        ),
        orders_attempted_total=meter.create_counter(
            name="demo_orders_attempted",
            description="Total order creations attempted",
            unit="1",
        ),
        orders_completed_total=meter.create_counter(
            name="demo_orders_completed",
            description="Total orders completed",
            unit="1",
        ),
        orders_failed_total=meter.create_counter(
            name="demo_orders_failed",
            description="Total orders failed",
            unit="1",
        ),
        payments_attempted_total=meter.create_counter(
            name="demo_payments_attempted",
            description="Total payment processing attempts",
            unit="1",
        ),
        payments_completed_total=meter.create_counter(
            name="demo_payments_completed",
            description="Total synthetic payments approved",
            unit="1",
        ),
        payments_declined_total=meter.create_counter(
            name="demo_payments_declined",
            description="Total business-level payment declines",
            unit="1",
        ),
        payments_technical_failures_total=meter.create_counter(
            name="demo_payments_technical_failures",
            description="Total technical payment service failures",
            unit="1",
        ),
        payment_duration_ms=meter.create_histogram(
            name="demo_payment_duration_ms",
            description="Payment processing duration in milliseconds",
            unit="ms",
        ),
        user_validations_total=meter.create_counter(
            name="demo_user_validations",
            description="Total user validation requests by outcome",
            unit="1",
        ),
        noise_high_cardinality_events_total=meter.create_counter(
            name="demo_noise_high_cardinality_events",
            description="Demonstration high-cardinality counter with bounded synthetic session IDs",
            unit="1",
        ),
    )


class _RequestMetricsMiddleware(BaseHTTPMiddleware):
    """Record bounded operational HTTP request metrics excluding health probes."""

    def __init__(self, app: FastAPI, telemetry: TelemetryRuntime) -> None:
        super().__init__(app)
        self._telemetry = telemetry

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if path in {"/health", "/ready"}:
            return await call_next(request)

        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            route = request.scope.get("route")
            route_template = getattr(route, "path", path)
            status_class = f"{status_code // 100}xx"
            attrs = {
                "http_method": request.method,
                "http_route": route_template,
                "status_class": status_class,
            }
            self._telemetry.metrics.http_requests_total.add(1, attrs)
            self._telemetry.metrics.http_request_duration_ms.record(duration_ms, attrs)
            if status_code >= 500:
                self._telemetry.metrics.http_technical_errors_total.add(1, attrs)


def setup_telemetry(app: FastAPI, settings: DemoServiceSettings) -> TelemetryRuntime:
    """Initialise OpenTelemetry tracing, metrics, logging, and FastAPI/HTTPX instrumentation."""
    global _HTTPX_INSTRUMENTED

    resource = Resource.create(
        {
            "service.name": settings.service_name,
            "service.namespace": settings.service_namespace,
            "service.version": settings.service_version,
            "deployment.environment": settings.deployment_environment,
        }
    )

    logger, logger_provider = configure_demo_logging(settings, resource)

    tracer_provider: TracerProvider | None = None
    meter_provider: MeterProvider | None = None

    if settings.otel_enabled:
        tracer_provider = TracerProvider(
            resource=resource,
            sampler=ParentBased(ALWAYS_ON),
        )
        span_exporter = OTLPSpanExporter(
            endpoint=settings.otel_exporter_otlp_endpoint,
            insecure=settings.otel_exporter_otlp_insecure,
        )
        tracer_provider.add_span_processor(BatchSpanProcessor(span_exporter))
        trace.set_tracer_provider(tracer_provider)

        metric_reader = PeriodicExportingMetricReader(
            OTLPMetricExporter(
                endpoint=settings.otel_exporter_otlp_endpoint,
                insecure=settings.otel_exporter_otlp_insecure,
            ),
            export_interval_millis=2000,
        )
        meter_provider = MeterProvider(resource=resource, metric_readers=[metric_reader])
        metrics.set_meter_provider(meter_provider)

        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=tracer_provider,
            meter_provider=meter_provider,
            excluded_urls="health,ready",
        )
        with _INIT_LOCK:
            if not _HTTPX_INSTRUMENTED:
                HTTPXClientInstrumentor().instrument()
                _HTTPX_INSTRUMENTED = True

    tracer = trace.get_tracer(f"demo.{settings.service_name}")
    meter = metrics.get_meter(f"demo.{settings.service_name}")
    demo_metrics = _create_metrics(meter, settings.service_name)

    runtime = TelemetryRuntime(
        settings=settings,
        logger=logger,
        tracer=tracer,
        metrics=demo_metrics,
        tracer_provider=tracer_provider,
        meter_provider=meter_provider,
        logger_provider=logger_provider,
    )
    app.add_middleware(_RequestMetricsMiddleware, telemetry=runtime)
    return runtime
