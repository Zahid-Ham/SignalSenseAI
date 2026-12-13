"""Instrumented synthetic Payment Service for SignalSense AI demo workload."""

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from common.config import DemoServiceSettings
from common.faults import (
    FaultDirective,
    apply_bounded_delay,
    enforce_fault_bounds,
    validate_correlation_id,
)
from common.instrumentation import TelemetryRuntime, setup_telemetry
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel, Field


class PaymentProcessRequest(FaultDirective):
    """Synthetic payment request (no real card/bank/financial data)."""

    order_id: str = Field(min_length=1, max_length=64)
    user_id: str = Field(min_length=1, max_length=64)
    amount_cents: int = Field(gt=0, le=100_000_000)
    currency: Literal["USD", "EUR", "GBP"] = "USD"
    payment_method: Literal["synthetic_card", "synthetic_wallet"] = "synthetic_card"


class PaymentProcessResponse(BaseModel):
    """Synthetic payment outcome."""

    transaction_id: str
    order_id: str
    status: Literal["approved", "declined"]
    amount_cents: int
    currency: str
    payment_method: str
    reason: str


def create_payment_app(settings: DemoServiceSettings | None = None) -> FastAPI:
    """Create and configure the Payment Service FastAPI application."""
    svc_settings = settings or DemoServiceSettings.from_env("payment-service", 8003)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rt: TelemetryRuntime = app.state.telemetry
        rt.logger.info(
            "service_startup service=%s port=%d env=%s",
            svc_settings.service_name,
            svc_settings.port,
            svc_settings.deployment_environment,
            extra={"operation": "startup", "outcome": "ready"},
        )
        try:
            yield
        finally:
            rt.logger.info(
                "service_shutdown service=%s",
                svc_settings.service_name,
                extra={"operation": "shutdown", "outcome": "complete"},
            )
            rt.shutdown()

    app = FastAPI(
        title="SignalSense Demo — Payment Service",
        version=svc_settings.service_version,
        lifespan=lifespan,
    )
    app.state.settings = svc_settings
    app.state.telemetry = setup_telemetry(app, svc_settings)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "healthy", "service": svc_settings.service_name}

    @app.get("/ready")
    def ready() -> dict[str, str]:
        return {"status": "ready", "service": svc_settings.service_name}

    @app.post("/api/v1/payments/process", response_model=PaymentProcessResponse)
    async def process_payment(
        payload: PaymentProcessRequest, request: Request
    ) -> PaymentProcessResponse | JSONResponse:
        rt: TelemetryRuntime = request.app.state.telemetry
        corr_id = validate_correlation_id(request.headers.get("X-Request-ID"))
        enforce_fault_bounds(
            payload,
            fault_controls_enabled=svc_settings.fault_controls_enabled,
            max_latency_ms=svc_settings.max_artificial_latency_ms,
        )

        start = time.perf_counter()
        rt.metrics.payments_attempted_total.add(
            1, {"payment_method": payload.payment_method, "currency": payload.currency}
        )

        with rt.tracer.start_as_current_span("payment.validate") as val_span:
            val_span.set_attribute("operation", "payment_validate")
            val_span.set_attribute("payment.method", payload.payment_method)
            val_span.set_attribute("payment.amount_cents", payload.amount_cents)

        with rt.tracer.start_as_current_span("payment.process") as proc_span:
            proc_span.set_attribute("operation", "payment_process")
            proc_span.set_attribute("fault.mode", payload.fault_mode)

            if (
                payload.noise_mode in {"high_cardinality", "all"}
                or svc_settings.noise_high_cardinality_enabled
            ):
                rt.record_high_cardinality_noise("payment_process", hint=payload.order_id)
            if (
                payload.noise_mode in {"repetitive_logs", "all"}
                or svc_settings.noise_repetitive_logs_enabled
            ):
                rt.emit_repetitive_logs("payment_process", correlation_id=corr_id)

            delay_ms = payload.latency_ms
            if payload.fault_mode == "slow" and delay_ms == 0:
                delay_ms = min(1200, svc_settings.max_artificial_latency_ms)
            elif payload.fault_mode == "timeout_simulation" and delay_ms == 0:
                delay_ms = min(2500, svc_settings.max_artificial_latency_ms)

            await apply_bounded_delay(delay_ms, svc_settings.max_artificial_latency_ms)

            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)

            if payload.fault_mode == "technical_error":
                proc_span.set_status(
                    Status(StatusCode.ERROR, "Controlled payment technical failure")
                )
                proc_span.set_attribute("outcome", "technical_error")
                rt.metrics.payments_technical_failures_total.add(
                    1, {"payment_method": payload.payment_method}
                )
                rt.metrics.payment_duration_ms.record(elapsed_ms, {"outcome": "technical_error"})
                rt.logger.error(
                    "payment_technical_failure order_id=%s duration_ms=%.2f",
                    payload.order_id,
                    elapsed_ms,
                    extra={
                        "operation": "payment_process",
                        "outcome": "technical_error",
                        "correlation_id": corr_id,
                    },
                )
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Controlled payment technical failure.",
                )

            if payload.fault_mode == "timeout_simulation":
                proc_span.set_status(Status(StatusCode.ERROR, "Controlled payment timeout"))
                proc_span.set_attribute("outcome", "timeout")
                rt.metrics.payments_technical_failures_total.add(
                    1, {"payment_method": payload.payment_method}
                )
                rt.metrics.payment_duration_ms.record(elapsed_ms, {"outcome": "timeout"})
                rt.logger.error(
                    "payment_timeout_simulated order_id=%s duration_ms=%.2f",
                    payload.order_id,
                    elapsed_ms,
                    extra={
                        "operation": "payment_process",
                        "outcome": "timeout",
                        "correlation_id": corr_id,
                    },
                )
                raise HTTPException(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    detail="Controlled payment gateway timeout.",
                )

            txn_id = f"txn-{uuid.uuid4().hex[:12]}"
            if payload.fault_mode == "payment_decline":
                # Expected business decline: do NOT mark span as technical error
                proc_span.set_attribute("outcome", "declined")
                rt.metrics.payments_declined_total.add(
                    1, {"payment_method": payload.payment_method}
                )
                rt.metrics.payment_duration_ms.record(elapsed_ms, {"outcome": "declined"})
                rt.logger.warning(
                    "payment_declined order_id=%s transaction_id=%s",
                    payload.order_id,
                    txn_id,
                    extra={
                        "operation": "payment_process",
                        "outcome": "declined",
                        "correlation_id": corr_id,
                    },
                )
                declined = PaymentProcessResponse(
                    transaction_id=txn_id,
                    order_id=payload.order_id,
                    status="declined",
                    amount_cents=payload.amount_cents,
                    currency=payload.currency,
                    payment_method=payload.payment_method,
                    reason="Synthetic payment declined (insufficient_funds_synthetic).",
                )
                return JSONResponse(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    content=declined.model_dump(mode="json"),
                )

            proc_span.set_attribute("outcome", "approved")
            rt.metrics.payments_completed_total.add(1, {"payment_method": payload.payment_method})
            rt.metrics.payment_duration_ms.record(elapsed_ms, {"outcome": "approved"})
            rt.logger.info(
                "payment_approved order_id=%s transaction_id=%s duration_ms=%.2f",
                payload.order_id,
                txn_id,
                elapsed_ms,
                extra={
                    "operation": "payment_process",
                    "outcome": "approved",
                    "correlation_id": corr_id,
                },
            )
            return PaymentProcessResponse(
                transaction_id=txn_id,
                order_id=payload.order_id,
                status="approved",
                amount_cents=payload.amount_cents,
                currency=payload.currency,
                payment_method=payload.payment_method,
                reason="Synthetic payment approved.",
            )

    return app


app = create_payment_app()
