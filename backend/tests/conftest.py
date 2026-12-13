"""Reusable Pytest fixtures for isolated SignalSense AI backend testing."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from app.core.config import Settings
from app.main import create_app
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session


@pytest.fixture
def tmp_db_path(tmp_path: Path) -> Path:
    """Return an isolated temporary SQLite database path."""
    return tmp_path / "test_signalsense.db"


@pytest.fixture
def make_settings(tmp_path: Path) -> Callable[..., Settings]:
    """Factory fixture for creating isolated Settings instances."""

    def _make(**overrides: object) -> Settings:
        default_db = tmp_path / "default_test.db"
        params: dict[str, object] = {
            "app_env": "testing",
            "debug": False,
            "database_url": f"sqlite:///{default_db.as_posix()}",
            "log_level": "INFO",
            "log_format": "text",
        }
        params.update(overrides)
        return Settings(**params)

    return _make


@pytest.fixture
def test_settings(make_settings: Callable[..., Settings], tmp_db_path: Path) -> Settings:
    """Return isolated Settings pointing to a temporary SQLite database."""
    return make_settings(database_url=f"sqlite:///{tmp_db_path.as_posix()}")


@pytest.fixture
def app_factory(make_settings: Callable[..., Settings]) -> Callable[..., FastAPI]:
    """Factory fixture for creating independent FastAPI application instances."""

    def _create(**setting_overrides: object) -> FastAPI:
        settings = make_settings(**setting_overrides)
        return create_app(settings=settings)

    return _create


@pytest.fixture
def app(test_settings: Settings) -> FastAPI:
    """Return a FastAPI application configured with isolated test settings."""
    return create_app(settings=test_settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    """Return a TestClient that executes full application lifespan startup and shutdown."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db_session(client: TestClient) -> Iterator[Session]:
    """Return a database session bound to the test application's session factory."""
    session_factory = client.app.state.session_factory
    session: Session = session_factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
