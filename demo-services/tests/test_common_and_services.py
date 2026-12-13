"""Unit and API tests for SignalSense AI instrumented demo microservices."""

import importlib.util
import logging
import os
import sys
from pathlib import Path

os.environ.setdefault("OTEL_ENABLED", "false")

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

DEMO_ROOT = Path(__file__).resolve().parents[1]
if str(DEMO_ROOT) not in sys.path:
    sys.path.insert(0, str(DEMO_ROOT))

from common.config import DemoServiceSettings  # noqa: E402
from common.faults import (  # noqa: E402
    FaultDirective,
    enforce_fault_bounds,
    validate_correlation_id,
)


def _load_service_module(service_dir: str, module_alias: str):
    path = DEMO_ROOT / service_dir / "main.py"
    spec = importlib.util.spec_from_file_location(module_alias, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


user_mod = _load_service_module("user-service", "demo_user_main")
payment_mod = _load_service_module("payment-service", "demo_payment_main")
order_mod = _load_service_module("order-service", "demo_order_main")
gateway_mod = _load_service_module("api-gateway", "demo_gateway_main")


def _test_settings(name: str, port: int, **overrides: object) -> DemoServiceSettings:
    params: dict[str, object] = {
        "service_name": name,
        "port": port,
        "otel_enabled": False,
        "max_artificial_latency_ms": 200,
        "noise_high_cardinality_max_keys": 3,
        "noise_repetitive_logs_count": 4,
    }
    params.update(overrides)
    return DemoServiceSettings(**params)


def test_config_validation_rejects_invalid_values() -> None:
    with pytest.raises(ValidationError):
        DemoServiceSettings(service_name="bad", port=0)
    with pytest.raises(ValidationError):
        DemoServiceSettings(service_name="bad", port=8001, http_timeout_seconds=0)
    with pytest.raises(ValidationError):
        DemoServiceSettings(service_name="bad", port=8001, max_artificial_latency_ms=20000)


def test_fault_control_bounds_and_correlation_id() -> None:
    assert validate_correlation_id("req-ok_1.2") == "req-ok_1.2"
    assert validate_correlation_id("bad\nheader") is None

    with pytest.raises(HTTPException) as disabled_exc:
        enforce_fault_bounds(
            FaultDirective(fault_mode="technical_error"),
            fault_controls_enabled=False,
            max_latency_ms=500,
        )
    assert disabled_exc.value.status_code == 403

    with pytest.raises(HTTPException) as latency_exc:
        enforce_fault_bounds(
            FaultDirective(fault_mode="slow", latency_ms=1000),
            fault_controls_enabled=True,
            max_latency_ms=500,
        )
    assert latency_exc.value.status_code == 422


def test_order_total_uses_exact_integer_math() -> None:
    items = [
        order_mod.OrderItem(sku="sku-1", quantity=3, unit_price_cents=1999),
        order_mod.OrderItem(sku="sku-2", quantity=2, unit_price_cents=500),
    ]
    assert order_mod.calculate_total_cents(items) == 6997


def test_user_service_endpoints() -> None:
    app = user_mod.create_user_app(_test_settings("user-service", 8004))
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 200
        assert client.get("/api/v1/users/user-101").status_code == 200
        assert client.get("/api/v1/users/missing-user").status_code == 404

        ok_resp = client.post("/api/v1/users/validate", json={"user_id": "user-101"})
        assert ok_resp.status_code == 200
        assert ok_resp.json()["valid"] is True

        inactive_resp = client.post("/api/v1/users/validate", json={"user_id": "user-103"})
        assert inactive_resp.status_code == 200
        assert inactive_resp.json()["valid"] is False

        err_resp = client.post(
            "/api/v1/users/validate",
            json={"user_id": "user-101", "fault_mode": "technical_error"},
        )
        assert err_resp.status_code == 500


def test_payment_service_outcomes() -> None:
    app = payment_mod.create_payment_app(_test_settings("payment-service", 8003))
    base_req = {
        "order_id": "ord-1",
        "user_id": "user-101",
        "amount_cents": 2500,
        "currency": "USD",
        "payment_method": "synthetic_card",
    }
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200

        ok = client.post("/api/v1/payments/process", json=base_req)
        assert ok.status_code == 200
        assert ok.json()["status"] == "approved"

        declined = client.post(
            "/api/v1/payments/process",
            json={**base_req, "fault_mode": "payment_decline"},
        )
        assert declined.status_code == 402
        assert declined.json()["status"] == "declined"

        tech_err = client.post(
            "/api/v1/payments/process",
            json={**base_req, "fault_mode": "technical_error"},
        )
        assert tech_err.status_code == 500

        timeout_sim = client.post(
            "/api/v1/payments/process",
            json={**base_req, "fault_mode": "timeout_simulation", "latency_ms": 10},
        )
        assert timeout_sim.status_code == 504


def test_noise_bounds_high_cardinality_and_repetitive_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = user_mod.create_user_app(_test_settings("user-service", 8004))
    rt = app.state.telemetry

    seen_keys: list[str] = []
    orig_add = rt.metrics.noise_high_cardinality_events_total.add

    def capture_add(amount: int, attributes: dict[str, str] | None = None) -> None:
        if attributes and "synthetic_session_id" in attributes:
            seen_keys.append(attributes["synthetic_session_id"])
        orig_add(amount, attributes)

    rt.metrics.noise_high_cardinality_events_total.add = capture_add  # type: ignore[method-assign]
    for _ in range(10):
        rt.record_high_cardinality_noise("test_op", hint="u")
    assert len(set(seen_keys)) == 3  # Capped at noise_high_cardinality_max_keys=3

    with caplog.at_level(logging.INFO, logger="demo.user-service"):
        rt.emit_repetitive_logs("test_op", correlation_id="corr-1")
    noise_msgs = [m for m in caplog.messages if "demo_noise_repetitive_log" in m]
    assert len(noise_msgs) == 4


def test_order_service_with_mocked_payment_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read().decode("utf-8")
        if "payment_decline" in body:
            return httpx.Response(
                402,
                json={
                    "transaction_id": "txn-decl",
                    "order_id": "ord-x",
                    "status": "declined",
                    "amount_cents": 1000,
                    "currency": "USD",
                    "payment_method": "synthetic_card",
                    "reason": "Declined.",
                },
            )
        if "timeout_simulation" in body:
            raise httpx.ReadTimeout("Simulated timeout")
        return httpx.Response(
            200,
            json={
                "transaction_id": "txn-ok",
                "order_id": "ord-x",
                "status": "approved",
                "amount_cents": 1000,
                "currency": "USD",
                "payment_method": "synthetic_card",
                "reason": "Approved.",
            },
        )

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app = order_mod.create_order_app(_test_settings("order-service", 8002), http_client=mock_client)
    order_payload = {
        "user_id": "user-101",
        "items": [{"sku": "sku-1", "quantity": 1, "unit_price_cents": 1000}],
    }
    with TestClient(app) as client:
        ok = client.post("/api/v1/orders", json=order_payload)
        assert ok.status_code == 201
        order_id = ok.json()["order_id"]
        assert client.get(f"/api/v1/orders/{order_id}").status_code == 200

        declined = client.post(
            "/api/v1/orders",
            json={**order_payload, "fault_mode": "payment_decline"},
        )
        assert declined.status_code == 402

        timed_out = client.post(
            "/api/v1/orders",
            json={**order_payload, "fault_mode": "timeout_simulation"},
        )
        assert timed_out.status_code == 504


def test_gateway_checkout_with_mocked_downstream() -> None:
    order_called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal order_called
        if request.url.path == "/api/v1/users/validate":
            if b"user-103" in request.content:
                return httpx.Response(
                    200,
                    json={
                        "valid": False,
                        "reason": "Account is inactive.",
                        "user": user_mod.SYNTHETIC_USERS["user-103"],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "valid": True,
                    "reason": "Account is active.",
                    "user": user_mod.SYNTHETIC_USERS["user-101"],
                },
            )
        if request.url.path == "/api/v1/orders":
            order_called = True
            return httpx.Response(
                201,
                json={
                    "order_id": "ord-123",
                    "status": "completed",
                    "total_cents": 1500,
                },
            )
        return httpx.Response(404, json={"detail": "Not found"})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app = gateway_mod.create_gateway_app(
        _test_settings("api-gateway", 8001), http_client=mock_client
    )
    with TestClient(app) as client:
        inactive = client.post(
            "/api/v1/checkout",
            json={
                "user_id": "user-103",
                "items": [{"sku": "sku-1", "quantity": 1, "unit_price_cents": 1500}],
            },
        )
        assert inactive.status_code == 403
        assert order_called is False

        ok = client.post(
            "/api/v1/checkout",
            json={
                "user_id": "user-101",
                "items": [{"sku": "sku-1", "quantity": 1, "unit_price_cents": 1500}],
            },
        )
        assert ok.status_code == 201
        assert order_called is True
