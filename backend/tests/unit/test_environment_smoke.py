"""Minimal environment and dependency-import smoke tests for SignalSense AI backend."""

import importlib
import sqlite3
import sys


def test_python_version_supported() -> None:
    """Verify Python 3.11+ interpreter is active."""
    assert sys.version_info >= (3, 11)


def test_sqlite_builtin_available() -> None:
    """Verify Python's built-in sqlite3 module works in-memory."""
    conn = sqlite3.connect(":memory:")
    try:
        cursor = conn.execute("SELECT sqlite_version()")
        version = cursor.fetchone()[0]
        assert isinstance(version, str) and len(version) > 0
    finally:
        conn.close()


def test_core_dependencies_importable() -> None:
    """Verify all required runtime packages import cleanly."""
    modules = [
        "fastapi",
        "uvicorn",
        "pydantic",
        "pydantic_settings",
        "dotenv",
        "sqlalchemy",
        "alembic",
        "httpx",
        "tenacity",
        "numpy",
        "pandas",
        "sklearn",
        "apscheduler",
        "yaml",
        "prometheus_client",
        "opentelemetry.trace",
        "opentelemetry.sdk.trace",
        "opentelemetry.exporter.otlp.proto.grpc.trace_exporter",
        "opentelemetry.instrumentation.fastapi",
        "opentelemetry.instrumentation.httpx",
        "opentelemetry.instrumentation.logging",
    ]
    for module_name in modules:
        mod = importlib.import_module(module_name)
        assert mod is not None


def test_minimal_asgi_app_compatibility() -> None:
    """Verify FastAPI/Starlette and HTTPX ASGI compatibility with a temporary in-memory app."""
    import httpx
    from fastapi import FastAPI

    temp_app = FastAPI(title="smoke-test")

    @temp_app.get("/_smoke")
    async def smoke_ping() -> dict[str, str]:
        return {"status": "ok"}

    import asyncio

    async def call_smoke() -> httpx.Response:
        transport = httpx.ASGITransport(app=temp_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.get("/_smoke")

    response = asyncio.run(call_smoke())
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
