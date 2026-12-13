"""Instrumented Order Service for SignalSense AI demo e-commerce workload."""

import asyncio
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

import httpx
from common.config import DemoServiceSettings
from common.faults import (
    FaultDirective,
    enforce_fault_bounds,
    validate_correlation_id,
)
from common.instrumentation import TelemetryRuntime, setup_telemetry
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel, Field

MAX_IN_MEMORY_ORDERS = 1000


class OrderItem(BaseModel):
    """Order line item using integer minor currency units."""

    sku: str = Field(min_length=1, max_length=32)
    quantity: int = Field(ge=1, le=100)
    unit_price_cents: int = Field(gt=0, le=10_000_000)


class OrderCreateRequest(FaultDirective):
    """Order creation request."""

    user_id: str = Field(min_length=1, max_length=64)
    items: list[OrderItem] = Field(min_length=1, max_length=25)
    currency: Literal["USD", "EUR", "GBP"] = "USD"
    payment_method: Literal["synthetic_card", "synthetic_wallet"] = "synthetic_card"


class PaymentOutcome(BaseModel):
    """Summary of the payment attempt."""

    transaction_id: str | None = None
    status: str
    reason: str


class OrderResponse(BaseModel):
    """Order record returned by the Order Service."""

    order_id: str
    user_id: str
    items: list[OrderItem]
    total_cents: int
    currency: str
    status: Literal["completed", "payment_declined", "failed_timeout", "failed_unavailable"]
    payment: PaymentOutcome


def calculate_total_cents(items: list[OrderItem]) -> int:
    """Compute exact integer total in minor currency units."""
    return sum(item.quantity * item.unit_price_cents for item in items)


def create_order_app(
    settings: DemoServiceSettings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    """Create and configure the Order Service FastAPI application."""
    svc_settings = settings or DemoServiceSettings.from_env("order-service", 8002)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rt: TelemetryRuntime = app.state.telemetry
        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=svc_settings.http_timeout_seconds)
        app.state.http_client = client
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
            if owns_client:
                await client.aclose()
            rt.logger.info(
                "service_shutdown service=%s",
                svc_settings.service_name,
                extra={"operation": "shutdown", "outcome": "complete"},
            )
            rt.shutdown()

    app = FastAPI(
        title="SignalSense Demo — Order Service",
        version=svc_settings.service_version,
        lifespan=lifespan,
    )
    app.state.settings = svc_settings
    app.state.telemetry = setup_telemetry(app, svc_settings)
    app.state.orders: OrderedDict[str, OrderResponse] = OrderedDict()
    app.state.orders_lock = asyncio.Lock()

    async def _store_order(order: OrderResponse) -> None:
        async with app.state.orders_lock:
            app.state.orders[order.order_id] = order
            while len(app.state.orders) > MAX_IN_MEMORY_ORDERS:
                app.state.orders.popitem(last=False)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "healthy", "service": svc_settings.service_name}

    @app.get("/ready")
    def ready() -> dict[str, str]:
        return {"status": "ready", "service": svc_settings.service_name}

    @app.post(
        "/api/v1/orders",
        response_model=OrderResponse,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_order(
        payload: OrderCreateRequest, request: Request
    ) -> OrderResponse | JSONResponse:
        rt: TelemetryRuntime = request.app.state.telemetry
        corr_id = validate_correlation_id(request.headers.get("X-Request-ID"))
        enforce_fault_bounds(
            payload,
            fault_controls_enabled=svc_settings.fault_controls_enabled,
            max_latency_ms=svc_settings.max_artificial_latency_ms,
        )

        rt.metrics.orders_attempted_total.add(1, {"currency": payload.currency})
        order_id = f"ord-{uuid.uuid4().hex[:12]}"

        if (
            payload.noise_mode in {"high_cardinality", "all"}
            or svc_settings.noise_high_cardinality_enabled
        ):
            rt.record_high_cardinality_noise("order_create", hint=order_id)
        if (
            payload.noise_mode in {"repetitive_logs", "all"}
            or svc_settings.noise_repetitive_logs_enabled
        ):
            rt.emit_repetitive_logs("order_create", correlation_id=corr_id)

        with rt.tracer.start_as_current_span("order.validate") as span:
            span.set_attribute("operation", "order_validate")
            span.set_attribute("order.item_count", len(payload.items))

        with rt.tracer.start_as_current_span("order.prepare") as span:
            total_cents = calculate_total_cents(payload.items)
            span.set_attribute("operation", "order_prepare")
            span.set_attribute("order.total_cents", total_cents)

        payment_payload = {
            "order_id": order_id,
            "user_id": payload.user_id,
            "amount_cents": total_cents,
            "currency": payload.currency,
            "payment_method": payload.payment_method,
            "fault_mode": payload.fault_mode,
            "latency_ms": payload.latency_ms,
            "noise_mode": payload.noise_mode,
        }
        headers = {"X-Request-ID": corr_id} if corr_id else {}

        client: httpx.AsyncClient = request.app.state.http_client
        with rt.tracer.start_as_current_span("order.payment_coordination") as pay_span:
            pay_span.set_attribute("operation", "payment_coordination")
            try:
                pay_resp = await client.post(
                    f"{svc_settings.payment_service_url}/api/v1/payments/process",
                    json=payment_payload,
                    headers=headers,
                )
            except httpx.TimeoutException as exc:
                pay_span.record_exception(exc)
                pay_span.set_status(Status(StatusCode.ERROR, "Payment service timed out"))
                rt.metrics.orders_failed_total.add(1, {"reason": "payment_timeout"})
                rt.logger.error(
                    "order_payment_timeout order_id=%s",
                    order_id,
                    extra={
                        "operation": "order_create",
                        "outcome": "timeout",
                        "correlation_id": corr_id,
                    },
                )
                failed_order = OrderResponse(
                    order_id=order_id,
                    user_id=payload.user_id,
                    items=payload.items,
                    total_cents=total_cents,
                    currency=payload.currency,
                    status="failed_timeout",
                    payment=PaymentOutcome(
                        status="timeout",
                        reason="Payment service timed out.",
                    ),
                )
                await _store_order(failed_order)
                return JSONResponse(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    content=failed_order.model_dump(mode="json"),
                )
            except httpx.RequestError as exc:
                pay_span.record_exception(exc)
                pay_span.set_status(Status(StatusCode.ERROR, "Payment service unreachable"))
                rt.metrics.orders_failed_total.add(1, {"reason": "payment_unavailable"})
                rt.logger.error(
                    "order_payment_unavailable order_id=%s error_type=%s",
                    order_id,
                    type(exc).__name__,
                    extra={
                        "operation": "order_create",
                        "outcome": "unavailable",
                        "correlation_id": corr_id,
                    },
                )
                failed_order = OrderResponse(
                    order_id=order_id,
                    user_id=payload.user_id,
                    items=payload.items,
                    total_cents=total_cents,
                    currency=payload.currency,
                    status="failed_unavailable",
                    payment=PaymentOutcome(
                        status="unavailable",
                        reason="Payment service is temporarily unavailable.",
                    ),
                )
                await _store_order(failed_order)
                return JSONResponse(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    content=failed_order.model_dump(mode="json"),
                )

        with rt.tracer.start_as_current_span("order.finalise") as fin_span:
            fin_span.set_attribute("operation", "order_finalise")
            if pay_resp.status_code == status.HTTP_200_OK:
                pay_data = pay_resp.json()
                order = OrderResponse(
                    order_id=order_id,
                    user_id=payload.user_id,
                    items=payload.items,
                    total_cents=total_cents,
                    currency=payload.currency,
                    status="completed",
                    payment=PaymentOutcome(
                        transaction_id=pay_data.get("transaction_id"),
                        status="approved",
                        reason=pay_data.get("reason", "Approved."),
                    ),
                )
                await _store_order(order)
                fin_span.set_attribute("outcome", "completed")
                rt.metrics.orders_completed_total.add(1, {"currency": payload.currency})
                rt.logger.info(
                    "order_completed order_id=%s total_cents=%d",
                    order_id,
                    total_cents,
                    extra={
                        "operation": "order_create",
                        "outcome": "completed",
                        "correlation_id": corr_id,
                    },
                )
                return order

            if pay_resp.status_code == status.HTTP_402_PAYMENT_REQUIRED:
                pay_data = pay_resp.json()
                order = OrderResponse(
                    order_id=order_id,
                    user_id=payload.user_id,
                    items=payload.items,
                    total_cents=total_cents,
                    currency=payload.currency,
                    status="payment_declined",
                    payment=PaymentOutcome(
                        transaction_id=pay_data.get("transaction_id"),
                        status="declined",
                        reason=pay_data.get("reason", "Payment declined."),
                    ),
                )
                await _store_order(order)
                fin_span.set_attribute("outcome", "payment_declined")
                rt.metrics.orders_failed_total.add(1, {"reason": "payment_declined"})
                rt.logger.warning(
                    "order_payment_declined order_id=%s",
                    order_id,
                    extra={
                        "operation": "order_create",
                        "outcome": "payment_declined",
                        "correlation_id": corr_id,
                    },
                )
                return JSONResponse(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    content=order.model_dump(mode="json"),
                )

            if pay_resp.status_code == status.HTTP_504_GATEWAY_TIMEOUT:
                fin_span.set_status(Status(StatusCode.ERROR, "Payment service returned 504"))
                rt.metrics.orders_failed_total.add(1, {"reason": "payment_timeout"})
                order = OrderResponse(
                    order_id=order_id,
                    user_id=payload.user_id,
                    items=payload.items,
                    total_cents=total_cents,
                    currency=payload.currency,
                    status="failed_timeout",
                    payment=PaymentOutcome(
                        status="timeout",
                        reason="Payment service timed out.",
                    ),
                )
                await _store_order(order)
                return JSONResponse(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    content=order.model_dump(mode="json"),
                )

            fin_span.set_status(
                Status(StatusCode.ERROR, f"Payment downstream error {pay_resp.status_code}")
            )
            rt.metrics.orders_failed_total.add(1, {"reason": "payment_technical_error"})
            rt.logger.error(
                "order_payment_downstream_error order_id=%s status=%d",
                order_id,
                pay_resp.status_code,
                extra={
                    "operation": "order_create",
                    "outcome": "technical_error",
                    "correlation_id": corr_id,
                },
            )
            order = OrderResponse(
                order_id=order_id,
                user_id=payload.user_id,
                items=payload.items,
                total_cents=total_cents,
                currency=payload.currency,
                status="failed_unavailable",
                payment=PaymentOutcome(
                    status="technical_error",
                    reason="Payment service returned a technical error.",
                ),
            )
            await _store_order(order)
            return JSONResponse(
                status_code=status.HTTP_502_BAD_GATEWAY,
                content=order.model_dump(mode="json"),
            )

    @app.get("/api/v1/orders/{order_id}", response_model=OrderResponse)
    async def get_order(order_id: str, request: Request) -> OrderResponse:
        async with app.state.orders_lock:
            order = app.state.orders.get(order_id)
        if order is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found.")
        return order

    return app


app = create_order_app()
