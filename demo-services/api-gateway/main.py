"""Instrumented API Gateway for SignalSense AI demo e-commerce workload."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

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


class CheckoutItem(BaseModel):
    """Line item for checkout or order creation."""

    sku: str = Field(min_length=1, max_length=32)
    quantity: int = Field(ge=1, le=100)
    unit_price_cents: int = Field(gt=0, le=10_000_000)


class CheckoutRequest(FaultDirective):
    """Complete checkout payload coordinating user validation and order/payment processing."""

    user_id: str = Field(min_length=1, max_length=64)
    items: list[CheckoutItem] = Field(min_length=1, max_length=25)
    currency: Literal["USD", "EUR", "GBP"] = "USD"
    payment_method: Literal["synthetic_card", "synthetic_wallet"] = "synthetic_card"


def create_gateway_app(
    settings: DemoServiceSettings | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    """Create and configure the API Gateway FastAPI application."""
    svc_settings = settings or DemoServiceSettings.from_env("api-gateway", 8001)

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
        title="SignalSense Demo — API Gateway",
        version=svc_settings.service_version,
        lifespan=lifespan,
    )
    app.state.settings = svc_settings
    app.state.telemetry = setup_telemetry(app, svc_settings)

    def _correlation_headers(request: Request) -> tuple[str, dict[str, str]]:
        corr_id = validate_correlation_id(request.headers.get("X-Request-ID")) or uuid.uuid4().hex
        return corr_id, {"X-Request-ID": corr_id}

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "healthy", "service": svc_settings.service_name}

    @app.get("/ready")
    async def ready(request: Request) -> JSONResponse:
        # Bounded check without recursive readiness cascade
        client: httpx.AsyncClient = request.app.state.http_client
        checks: dict[str, str] = {}
        for name, base_url in (
            ("user_service", svc_settings.user_service_url),
            ("order_service", svc_settings.order_service_url),
        ):
            try:
                resp = await client.get(f"{base_url}/health", timeout=1.5)
                checks[name] = "healthy" if resp.status_code == 200 else "unavailable"
            except httpx.HTTPError:
                checks[name] = "unavailable"
        all_ok = all(v == "healthy" for v in checks.values())
        return JSONResponse(
            status_code=status.HTTP_200_OK if all_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "ready" if all_ok else "not_ready",
                "downstream": checks,
            },
        )

    @app.get("/api/v1/users/{user_id}")
    async def proxy_get_user(user_id: str, request: Request) -> JSONResponse:
        corr_id, headers = _correlation_headers(request)
        client: httpx.AsyncClient = request.app.state.http_client
        try:
            resp = await client.get(
                f"{svc_settings.user_service_url}/api/v1/users/{user_id}",
                headers=headers,
            )
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="User service timed out.",
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="User service unavailable.",
            ) from exc
        headers_out = {"X-Request-ID": corr_id}
        return JSONResponse(status_code=resp.status_code, content=resp.json(), headers=headers_out)

    @app.post("/api/v1/orders")
    async def proxy_create_order(payload: CheckoutRequest, request: Request) -> JSONResponse:
        enforce_fault_bounds(
            payload,
            fault_controls_enabled=svc_settings.fault_controls_enabled,
            max_latency_ms=svc_settings.max_artificial_latency_ms,
        )
        corr_id, headers = _correlation_headers(request)
        client: httpx.AsyncClient = request.app.state.http_client
        try:
            resp = await client.post(
                f"{svc_settings.order_service_url}/api/v1/orders",
                json=payload.model_dump(mode="json"),
                headers=headers,
            )
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Order service timed out.",
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Order service unavailable.",
            ) from exc
        return JSONResponse(
            status_code=resp.status_code,
            content=resp.json(),
            headers={"X-Request-ID": corr_id},
        )

    @app.get("/api/v1/orders/{order_id}")
    async def proxy_get_order(order_id: str, request: Request) -> JSONResponse:
        corr_id, headers = _correlation_headers(request)
        client: httpx.AsyncClient = request.app.state.http_client
        try:
            resp = await client.get(
                f"{svc_settings.order_service_url}/api/v1/orders/{order_id}",
                headers=headers,
            )
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Order service timed out.",
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Order service unavailable.",
            ) from exc
        return JSONResponse(
            status_code=resp.status_code,
            content=resp.json(),
            headers={"X-Request-ID": corr_id},
        )

    @app.post("/api/v1/checkout")
    async def checkout(payload: CheckoutRequest, request: Request) -> JSONResponse:
        rt: TelemetryRuntime = request.app.state.telemetry
        enforce_fault_bounds(
            payload,
            fault_controls_enabled=svc_settings.fault_controls_enabled,
            max_latency_ms=svc_settings.max_artificial_latency_ms,
        )
        corr_id, headers = _correlation_headers(request)
        client: httpx.AsyncClient = request.app.state.http_client

        if (
            payload.noise_mode in {"high_cardinality", "all"}
            or svc_settings.noise_high_cardinality_enabled
        ):
            rt.record_high_cardinality_noise("checkout", hint=payload.user_id)
        if (
            payload.noise_mode in {"repetitive_logs", "all"}
            or svc_settings.noise_repetitive_logs_enabled
        ):
            rt.emit_repetitive_logs("checkout", correlation_id=corr_id)

        with rt.tracer.start_as_current_span("gateway.checkout") as span:
            span.set_attribute("operation", "checkout")
            span.set_attribute("fault.mode", payload.fault_mode)

            # Step 1: Validate synthetic user
            try:
                user_resp = await client.post(
                    f"{svc_settings.user_service_url}/api/v1/users/validate",
                    json={"user_id": payload.user_id},
                    headers=headers,
                )
            except httpx.TimeoutException as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, "User service timed out"))
                return JSONResponse(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    content={"detail": "User service timed out."},
                    headers={"X-Request-ID": corr_id},
                )
            except httpx.RequestError as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, "User service unavailable"))
                return JSONResponse(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    content={"detail": "User service unavailable."},
                    headers={"X-Request-ID": corr_id},
                )

            if user_resp.status_code != status.HTTP_200_OK:
                return JSONResponse(
                    status_code=user_resp.status_code,
                    content=user_resp.json(),
                    headers={"X-Request-ID": corr_id},
                )

            user_data: dict[str, Any] = user_resp.json()
            if not user_data.get("valid", False):
                rt.logger.warning(
                    "checkout_rejected_inactive_user user_id=%s",
                    payload.user_id,
                    extra={
                        "operation": "checkout",
                        "outcome": "inactive_user",
                        "correlation_id": corr_id,
                    },
                )
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": user_data.get("reason", "User account is inactive.")},
                    headers={"X-Request-ID": corr_id},
                )

            # Step 2: Forward order + payment request to Order Service
            try:
                order_resp = await client.post(
                    f"{svc_settings.order_service_url}/api/v1/orders",
                    json=payload.model_dump(mode="json"),
                    headers=headers,
                )
            except httpx.TimeoutException as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, "Order service timed out"))
                return JSONResponse(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    content={"detail": "Order service timed out."},
                    headers={"X-Request-ID": corr_id},
                )
            except httpx.RequestError as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, "Order service unavailable"))
                return JSONResponse(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    content={"detail": "Order service unavailable."},
                    headers={"X-Request-ID": corr_id},
                )

            if order_resp.status_code >= 500:
                span.set_status(
                    Status(
                        StatusCode.ERROR,
                        f"Order service returned {order_resp.status_code}",
                    )
                )
                rt.logger.error(
                    "checkout_downstream_failure status=%d",
                    order_resp.status_code,
                    extra={
                        "operation": "checkout",
                        "outcome": "downstream_error",
                        "correlation_id": corr_id,
                    },
                )
            else:
                rt.logger.info(
                    "checkout_completed status=%d",
                    order_resp.status_code,
                    extra={
                        "operation": "checkout",
                        "outcome": "completed",
                        "correlation_id": corr_id,
                    },
                )

            return JSONResponse(
                status_code=order_resp.status_code,
                content=order_resp.json(),
                headers={"X-Request-ID": corr_id},
            )

    return app


app = create_gateway_app()
