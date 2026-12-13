"""Unit tests for centralised application configuration."""

from pathlib import Path

import pytest
from app.core.config import REPO_ROOT, Settings
from pydantic import ValidationError


def test_default_settings_load_correctly() -> None:
    """Verify default Settings values and repository-anchored SQLite resolution."""
    settings = Settings(_env_file=None)
    assert settings.app_name == "SignalSense AI"
    assert settings.api_title == "SignalSense AI API"
    assert settings.api_v1_prefix == "/api/v1"
    assert settings.app_port == 8000
    assert settings.cors_allow_credentials is False
    expected_db = (REPO_ROOT / "data" / "database" / "signalsense.db").resolve()
    assert settings.sqlite_database_path == expected_db
    assert settings.resolved_database_url == f"sqlite:///{expected_db.as_posix()}"


def test_environment_overrides_respected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Verify environment variables override default Settings fields."""
    custom_db = tmp_path / "env_override.db"
    monkeypatch.setenv("APP_NAME", "Custom SignalSense")
    monkeypatch.setenv("APP_PORT", "9100")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{custom_db.as_posix()}")

    settings = Settings(_env_file=None)
    assert settings.app_name == "Custom SignalSense"
    assert settings.app_port == 9100
    assert settings.log_level == "DEBUG"
    assert settings.sqlite_database_path == custom_db.resolve()


def test_relative_database_path_consistent_across_cwd(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify relative SQLite paths resolve to REPO_ROOT regardless of working directory."""
    monkeypatch.chdir(tmp_path)
    settings = Settings(_env_file=None, database_url="sqlite:///data/database/signalsense.db")
    expected = (REPO_ROOT / "data" / "database" / "signalsense.db").resolve()
    assert settings.sqlite_database_path == expected


def test_absolute_database_path_supported(tmp_path: Path) -> None:
    """Verify explicit absolute SQLite paths are preserved."""
    abs_db = (tmp_path / "absolute.db").resolve()
    settings = Settings(_env_file=None, database_url=f"sqlite:///{abs_db.as_posix()}")
    assert settings.sqlite_database_path == abs_db
    assert settings.resolved_database_url == f"sqlite:///{abs_db.as_posix()}"


def test_cors_origins_parsing() -> None:
    """Verify CORS origins parse from comma-separated strings, JSON lists, and Python lists."""
    from_csv = Settings(
        _env_file=None,
        cors_origins="http://localhost:5173, http://127.0.0.1:5173",
    )
    assert from_csv.cors_origins == ["http://localhost:5173", "http://127.0.0.1:5173"]

    from_json = Settings(
        _env_file=None,
        cors_origins='["http://localhost:3000"]',
    )
    assert from_json.cors_origins == ["http://localhost:3000"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"app_port": 0},
        {"app_port": 70000},
        {"api_v1_prefix": "api/v1"},
        {"api_v1_prefix": "/api/v1/"},
        {"prometheus_url": "ftp://localhost:9090"},
        {"cors_origins": ["not-a-url"]},
        {"cors_origins": ["*"], "cors_allow_credentials": True},
        {"http_timeout_seconds": 0},
        {"database_timeout_seconds": -1},
        {"telemetry_analysis_interval_seconds": 1},
        {"incident_analysis_interval_seconds": 2},
        {"database_url": "postgresql://localhost/db"},
    ],
)
def test_invalid_configuration_rejected(kwargs: dict[str, object]) -> None:
    """Verify invalid ports, URLs, intervals, timeouts, and CORS combinations fail validation."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **kwargs)
