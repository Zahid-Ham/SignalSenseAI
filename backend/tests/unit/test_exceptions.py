"""Unit tests for centralised exception hierarchy and FastAPI error handlers."""

from app.core.exceptions import (
    ConflictError,
    DatabaseUnavailableError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationAppError,
    register_exception_handlers,
)
from app.core.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from fastapi import FastAPI, HTTPException, Query
from fastapi.testclient import TestClient


def _build_exception_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    @app.get("/not-found")
    def trigger_not_found() -> None:
        raise NotFoundError("Item not found.")

    @app.get("/conflict")
    def trigger_conflict() -> None:
        raise ConflictError("Duplicate item.")

    @app.get("/validation-app")
    def trigger_validation_app() -> None:
        raise ValidationAppError("Invalid parameter.", details={"field": "limit"})

    @app.get("/unavailable")
    def trigger_unavailable() -> None:
        raise ServiceUnavailableError("Downstream busy.", headers={"Retry-After": "30"})

    @app.get("/db-unavailable")
    def trigger_db_unavailable() -> None:
        raise DatabaseUnavailableError()

    @app.get("/http-exc")
    def trigger_http_exc() -> None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.get("/query-validate")
    def trigger_query_validate(count: int = Query(..., ge=1)) -> dict[str, int]:
        return {"count": count}

    @app.get("/crash")
    def trigger_crash() -> None:
        raise RuntimeError("secret-db-path C:/private/secret.db leaked")

    return app


def test_app_exceptions_return_structured_responses() -> None:
    """Verify application exceptions return expected status codes, codes, and request IDs."""
    client = TestClient(_build_exception_app(), raise_server_exceptions=False)

    r1 = client.get("/not-found", headers={REQUEST_ID_HEADER: "err-1"})
    assert r1.status_code == 404
    assert r1.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
    assert r1.json()["error"]["request_id"] == "err-1"
    assert r1.headers[REQUEST_ID_HEADER] == "err-1"

    r2 = client.get("/conflict")
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "CONFLICT"

    r3 = client.get("/validation-app")
    assert r3.status_code == 422
    assert r3.json()["error"]["details"] == {"field": "limit"}

    r4 = client.get("/unavailable")
    assert r4.status_code == 503
    assert r4.headers["Retry-After"] == "30"

    r5 = client.get("/db-unavailable")
    assert r5.status_code == 503
    assert r5.json()["error"]["code"] == "DATABASE_UNAVAILABLE"


def test_http_exception_headers_and_404_routes() -> None:
    """Verify HTTPException headers are preserved and unknown routes return structured 404."""
    client = TestClient(_build_exception_app(), raise_server_exceptions=False)

    auth_resp = client.get("/http-exc")
    assert auth_resp.status_code == 401
    assert auth_resp.headers["WWW-Authenticate"] == "Bearer"
    assert auth_resp.json()["error"]["code"] == "UNAUTHORIZED"

    missing_resp = client.get("/does-not-exist", headers={REQUEST_ID_HEADER: "missing-404"})
    assert missing_resp.status_code == 404
    assert missing_resp.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
    assert missing_resp.json()["error"]["request_id"] == "missing-404"


def test_validation_and_unexpected_errors() -> None:
    """Verify validation details are safe and unexpected errors mask internal details."""
    client = TestClient(_build_exception_app(), raise_server_exceptions=False)

    val_resp = client.get("/query-validate?count=0")
    assert val_resp.status_code == 422
    body = val_resp.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert isinstance(body["error"]["details"], list)
    assert body["error"]["request_id"] is not None

    crash_resp = client.get("/crash", headers={REQUEST_ID_HEADER: "crash-500"})
    assert crash_resp.status_code == 500
    crash_body = crash_resp.json()
    assert crash_body["error"]["code"] == "INTERNAL_SERVER_ERROR"
    assert crash_body["error"]["message"] == "An unexpected internal error occurred."
    assert crash_body["error"]["details"] is None
    assert crash_body["error"]["request_id"] == "crash-500"
    assert "secret" not in crash_resp.text
