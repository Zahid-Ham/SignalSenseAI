"""Structured logging with OpenTelemetry OTLP export for demo microservices."""

import logging
import sys
import time
from typing import Any

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.log_exporter import OTLPLogExporter
from opentelemetry.logs import SeverityNumber, set_logger_provider
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.resources import Resource

from common.config import DemoServiceSettings

_HANDLER_MARKER = "_signalsense_demo_handler"
_OTEL_HANDLER_MARKER = "_signalsense_demo_otel_handler"

_SEVERITY_MAP = {
    logging.DEBUG: SeverityNumber.DEBUG,
    logging.INFO: SeverityNumber.INFO,
    logging.WARNING: SeverityNumber.WARN,
    logging.ERROR: SeverityNumber.ERROR,
    logging.CRITICAL: SeverityNumber.FATAL,
}


class _TraceContextFilter(logging.Filter):
    """Attach active OpenTelemetry trace_id and span_id to standard log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        span = trace.get_current_span()
        ctx = span.get_span_context() if span else None
        if ctx and ctx.is_valid:
            record.trace_id = format(ctx.trace_id, "032x")
            record.span_id = format(ctx.span_id, "016x")
        else:
            record.trace_id = "0" * 32
            record.span_id = "0" * 16
        return True


class _OTelLogBridgeHandler(logging.Handler):
    """Forward application logger records to OpenTelemetry LoggerProvider safely."""

    def __init__(self, logger_provider: LoggerProvider, service_name: str) -> None:
        super().__init__()
        self._otel_logger = logger_provider.get_logger(f"demo.{service_name}")
        self._service_name = service_name

    def emit(self, record: logging.LogRecord) -> None:
        # Prevent recursive logging from OTel/gRPC/HTTPX internals
        if not record.name.startswith("demo."):
            return
        try:
            attrs: dict[str, Any] = {
                "service.name": self._service_name,
                "logger.name": record.name,
                "trace_id": getattr(record, "trace_id", "0" * 32),
                "span_id": getattr(record, "span_id", "0" * 16),
            }
            for key in ("operation", "outcome", "correlation_id", "noise_type"):
                val = getattr(record, key, None)
                if val is not None:
                    attrs[key] = str(val)
            self._otel_logger.emit(
                body=record.getMessage(),
                severity_text=record.levelname,
                severity_number=_SEVERITY_MAP.get(record.levelno, SeverityNumber.INFO),
                attributes=attrs,
            )
        except Exception:
            # Never crash the monitored application due to telemetry export failures
            pass


class _UTCFormatter(logging.Formatter):
    converter = time.gmtime

    def __init__(self) -> None:
        super().__init__(
            fmt="%(asctime)s | %(levelname)-8s | %(name)s | trace=%(trace_id)s | %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%SZ",
        )


def configure_demo_logging(
    settings: DemoServiceSettings, resource: Resource
) -> tuple[logging.Logger, LoggerProvider | None]:
    """Configure stdout and optional OTLP logging for a demo microservice."""
    logger = logging.getLogger(f"demo.{settings.service_name}")
    level = getattr(logging, settings.log_level, logging.INFO)
    logger.setLevel(level)
    logger.propagate = False

    for h in list(logger.handlers):
        if getattr(h, _HANDLER_MARKER, False) or getattr(h, _OTEL_HANDLER_MARKER, False):
            logger.removeHandler(h)
            h.close()

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(level)
    stream_handler.addFilter(_TraceContextFilter())
    stream_handler.setFormatter(_UTCFormatter())
    setattr(stream_handler, _HANDLER_MARKER, True)
    logger.addHandler(stream_handler)

    logger_provider: LoggerProvider | None = None
    if settings.otel_enabled:
        logger_provider = LoggerProvider(resource=resource)
        exporter = OTLPLogExporter(
            endpoint=settings.otel_exporter_otlp_endpoint,
            insecure=settings.otel_exporter_otlp_insecure,
        )
        logger_provider.add_log_record_processor(BatchLogRecordProcessor(exporter))
        set_logger_provider(logger_provider)

        otel_handler = _OTelLogBridgeHandler(logger_provider, settings.service_name)
        otel_handler.setLevel(level)
        otel_handler.addFilter(_TraceContextFilter())
        setattr(otel_handler, _OTEL_HANDLER_MARKER, True)
        logger.addHandler(otel_handler)

    return logger, logger_provider
