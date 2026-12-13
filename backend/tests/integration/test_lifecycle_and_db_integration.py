"""Integration tests for application lifecycle, logging, and real SQLite connectivity."""

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from app.api.dependencies import get_db_session
from app.core.logging import LOGGER_NAME, configure_logging
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session


def test_lifecycle_initialises_and_disposes_resources_and_isolates_apps(
    app_factory: Callable[..., FastAPI], tmp_path: Path
) -> None:
    """14 & 15. Lifespan initialises/disposes DB resources and keeps app instances isolated."""
    db_one = tmp_path / "app_one.db"
    db_two = tmp_path / "app_two.db"

    app_one = app_factory(
        app_name="SignalSense One",
        database_url=f"sqlite:///{db_one.as_posix()}",
    )
    app_two = app_factory(
        app_name="SignalSense Two",
        database_url=f"sqlite:///{db_two.as_posix()}",
    )

    with TestClient(app_one) as client_one, TestClient(app_two) as client_two:
        assert hasattr(app_one.state, "db_engine")
        assert hasattr(app_two.state, "db_engine")
        assert app_one.state.db_engine is not app_two.state.db_engine

        r1 = client_one.get("/api/v1/version")
        r2 = client_two.get("/api/v1/version")
        assert r1.json()["name"] == "SignalSense One"
        assert r2.json()["name"] == "SignalSense Two"
        assert db_one.exists()
        assert db_two.exists()


def test_real_sqlite_session_dependency_integration(
    app_factory: Callable[..., FastAPI], tmp_path: Path
) -> None:
    """Verify real SQLite file connection and request-scoped session dependency."""
    db_file = tmp_path / "integration_real.db"
    test_app = app_factory(database_url=f"sqlite:///{db_file.as_posix()}")

    @test_app.get("/_integration/db-check")
    def db_check(session: Annotated[Session, Depends(get_db_session)]) -> dict[str, int]:
        select_one = session.execute(text("SELECT 1")).scalar_one()
        fk_pragma = session.execute(text("PRAGMA foreign_keys")).scalar_one()
        return {"select_one": select_one, "foreign_keys": fk_pragma}

    with TestClient(test_app) as client:
        response = client.get("/_integration/db-check")
        assert response.status_code == 200
        assert response.json() == {"select_one": 1, "foreign_keys": 1}


def test_logging_idempotency_and_json_format() -> None:
    """Verify repeated configure_logging calls do not duplicate handlers and JSON format works."""
    configure_logging("INFO", "text")
    logger = configure_logging("DEBUG", "json")
    managed_handlers = [h for h in logger.handlers if getattr(h, "_signalsense_managed", False)]
    assert len(managed_handlers) == 1

    formatter = managed_handlers[0].formatter
    assert formatter is not None
    record = logging.LogRecord(
        name=LOGGER_NAME,
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="structured_test",
        args=(),
        exc_info=None,
    )
    record.request_id = "req-json-1"
    parsed = json.loads(formatter.format(record))
    assert parsed["level"] == "INFO"
    assert parsed["request_id"] == "req-json-1"
    assert parsed["message"] == "structured_test"
