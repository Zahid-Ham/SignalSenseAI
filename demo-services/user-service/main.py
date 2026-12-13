"""Instrumented User Service for SignalSense AI demo e-commerce workload."""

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
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel, Field

# Deterministic synthetic user records (no real personal information)
SYNTHETIC_USERS: dict[str, dict[str, str]] = {
    "user-101": {
        "user_id": "user-101",
        "display_name": "Demo Customer Alpha",
        "account_status": "active",
        "customer_tier": "premium",
        "region": "us-east",
    },
    "user-102": {
        "user_id": "user-102",
        "display_name": "Demo Customer Beta",
        "account_status": "active",
        "customer_tier": "standard",
        "region": "eu-west",
    },
    "user-103": {
        "user_id": "user-103",
        "display_name": "Demo Customer Gamma",
        "account_status": "inactive",
        "customer_tier": "standard",
        "region": "us-west",
    },
    "user-104": {
        "user_id": "user-104",
        "display_name": "Demo Customer Delta",
        "account_status": "active",
        "customer_tier": "enterprise",
        "region": "ap-south",
    },
}


class UserRecord(BaseModel):
    """Synthetic customer record."""

    user_id: str
    display_name: str
    account_status: Literal["active", "inactive"]
    customer_tier: str
    region: str


class UserValidateRequest(FaultDirective):
    """User validation payload with optional bounded fault/noise controls."""

    user_id: str = Field(min_length=1, max_length=64)


class UserValidateResponse(BaseModel):
    """Result of validating a synthetic customer account."""

    valid: bool
    reason: str
    user: UserRecord


def create_user_app(settings: DemoServiceSettings | None = None) -> FastAPI:
    """Create and configure the User Service FastAPI application."""
    svc_settings = settings or DemoServiceSettings.from_env("user-service", 8004)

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
        title="SignalSense Demo — User Service",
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

    @app.get("/api/v1/users/{user_id}", response_model=UserRecord)
    async def get_user(user_id: str, request: Request) -> UserRecord:
        rt: TelemetryRuntime = request.app.state.telemetry
        corr_id = validate_correlation_id(request.headers.get("X-Request-ID"))
        with rt.tracer.start_as_current_span("user.lookup") as span:
            span.set_attribute("operation", "user_lookup")
            record = SYNTHETIC_USERS.get(user_id)
            if record is None:
                span.set_attribute("outcome", "not_found")
                rt.logger.warning(
                    "user_lookup_not_found user_id=%s",
                    user_id,
                    extra={
                        "operation": "user_lookup",
                        "outcome": "not_found",
                        "correlation_id": corr_id,
                    },
                )
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
            span.set_attribute("outcome", "found")
            rt.logger.info(
                "user_lookup_success user_id=%s tier=%s",
                user_id,
                record["customer_tier"],
                extra={
                    "operation": "user_lookup",
                    "outcome": "success",
                    "correlation_id": corr_id,
                },
            )
            return UserRecord(**record)

    @app.post("/api/v1/users/validate", response_model=UserValidateResponse)
    async def validate_user(payload: UserValidateRequest, request: Request) -> UserValidateResponse:
        rt: TelemetryRuntime = request.app.state.telemetry
        corr_id = validate_correlation_id(request.headers.get("X-Request-ID"))
        enforce_fault_bounds(
            payload,
            fault_controls_enabled=svc_settings.fault_controls_enabled,
            max_latency_ms=svc_settings.max_artificial_latency_ms,
        )

        with rt.tracer.start_as_current_span("user.validate") as span:
            span.set_attribute("operation", "user_validate")
            await apply_bounded_delay(payload.latency_ms, svc_settings.max_artificial_latency_ms)

            if (
                payload.noise_mode in {"high_cardinality", "all"}
                or svc_settings.noise_high_cardinality_enabled
            ):
                rt.record_high_cardinality_noise("user_validate", hint=payload.user_id)
            if (
                payload.noise_mode in {"repetitive_logs", "all"}
                or svc_settings.noise_repetitive_logs_enabled
            ):
                rt.emit_repetitive_logs("user_validate", correlation_id=corr_id)

            if payload.fault_mode == "technical_error":
                span.set_status(
                    Status(StatusCode.ERROR, "Controlled user service technical failure")
                )
                span.set_attribute("outcome", "technical_error")
                rt.metrics.user_validations_total.add(1, {"outcome": "technical_error"})
                rt.logger.error(
                    "user_validation_technical_failure user_id=%s",
                    payload.user_id,
                    extra={
                        "operation": "user_validate",
                        "outcome": "technical_error",
                        "correlation_id": corr_id,
                    },
                )
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Controlled user service technical error.",
                )

            record = SYNTHETIC_USERS.get(payload.user_id)
            if record is None:
                span.set_attribute("outcome", "not_found")
                rt.metrics.user_validations_total.add(1, {"outcome": "not_found"})
                rt.logger.warning(
                    "user_validation_not_found user_id=%s",
                    payload.user_id,
                    extra={
                        "operation": "user_validate",
                        "outcome": "not_found",
                        "correlation_id": corr_id,
                    },
                )
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

            user_obj = UserRecord(**record)
            is_valid = user_obj.account_status == "active"
            outcome = "valid" if is_valid else "inactive"
            span.set_attribute("outcome", outcome)
            rt.metrics.user_validations_total.add(1, {"outcome": outcome})
            rt.logger.info(
                "user_validation_completed user_id=%s outcome=%s",
                payload.user_id,
                outcome,
                extra={
                    "operation": "user_validate",
                    "outcome": outcome,
                    "correlation_id": corr_id,
                },
            )
            return UserValidateResponse(
                valid=is_valid,
                reason="Account is active." if is_valid else "Account is inactive.",
                user=user_obj,
            )

    return app


app = create_user_app()
