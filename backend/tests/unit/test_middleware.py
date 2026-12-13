"""Unit tests for request-context middleware, correlation IDs, and timing."""

import asyncio
import logging

import httpx
import pytest
from app.core.logging import configure_logging
from app.core.middleware import REQUEST_ID_HEADER, RequestContextMiddleware, resolve_request_id
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient


def _build_middleware_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)

    @app.get("/echo-id")
    async def echo_id(request: Request) -> dict[str, str | None]:
        await asyncio.sleep(0.005)
        return {"request_id": getattr(request.state, "request_id", None)}

    return app


def test_generates_request_id_when_absent() -> None:
    """Verify requests without X-Request-ID receive a generated identifier."""
    client = TestClient(_build_middleware_app())
    response = client.get("/echo-id")
    assert response.status_code == 200
    header_id = response.headers.get(REQUEST_ID_HEADER)
    assert header_id is not None and len(header_id) == 32
    assert response.json()["request_id"] == header_id


def test_preserves_valid_incoming_request_id() -> None:
    """Verify safe incoming X-Request-ID values are preserved."""
    client = TestClient(_build_middleware_app())
    response = client.get("/echo-id", headers={REQUEST_ID_HEADER: "req-123_abc.456"})
    assert response.status_code == 200
    assert response.headers[REQUEST_ID_HEADER] == "req-123_abc.456"
    assert response.json()["request_id"] == "req-123_abc.456"


@pytest.mark.parametrize(
    "bad_id",
    [
        "invalid\nnewline",
        "bad header with spaces",
        "x" * 65,
        "<script>alert(1)</script>",
    ],
)
def test_replaces_invalid_request_id(bad_id: str) -> None:
    """Verify unsafe or oversized incoming X-Request-ID values are replaced."""
    resolved = resolve_request_id(bad_id)
    assert resolved != bad_id
    assert len(resolved) == 32


def test_concurrent_request_contexts_isolated() -> None:
    """Verify concurrent requests keep distinct request IDs without cross-talk."""
    app = _build_middleware_app()

    async def run_concurrent() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r1, r2 = await asyncio.gather(
                client.get("/echo-id", headers={REQUEST_ID_HEADER: "req-one"}),
                client.get("/echo-id", headers={REQUEST_ID_HEADER: "req-two"}),
            )
            assert r1.headers[REQUEST_ID_HEADER] == "req-one"
            assert r1.json()["request_id"] == "req-one"
            assert r2.headers[REQUEST_ID_HEADER] == "req-two"
            assert r2.json()["request_id"] == "req-two"

    asyncio.run(run_concurrent())


def test_request_duration_logged(caplog: pytest.LogCaptureFixture) -> None:
    """Verify middleware logs HTTP method, path, status, and duration_ms."""
    configure_logging("INFO", "text")
    logger = logging.getLogger("signalsense.middleware")
    logger.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="signalsense.middleware"):
            client = TestClient(_build_middleware_app())
            response = client.get("/echo-id")
            assert response.status_code == 200
        expected = "http_request method=GET path=/echo-id status=200 duration_ms="
        assert any(expected in msg for msg in caplog.messages)
    finally:
        logger.propagate = False
