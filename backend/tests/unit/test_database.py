"""Unit tests for SQLAlchemy engine, SQLite pragmas, sessions, and connectivity checks."""

from pathlib import Path

from app.core.config import Settings
from app.db.session import (
    check_database_connectivity,
    create_db_engine,
    create_session_factory,
    dispose_db_engine,
)
from sqlalchemy import text


def test_database_engine_and_foreign_keys_enabled(tmp_path: Path) -> None:
    """Verify engine creates parent directory, connects, and enables SQLite foreign keys."""
    db_file = tmp_path / "nested" / "dir" / "unit_test.db"
    settings = Settings(_env_file=None, database_url=f"sqlite:///{db_file.as_posix()}")

    engine = create_db_engine(settings)
    try:
        assert db_file.parent.exists()
        ok, err = check_database_connectivity(engine)
        assert ok is True
        assert err is None

        with engine.connect() as conn:
            fk_enabled = conn.execute(text("PRAGMA foreign_keys")).scalar_one()
            assert fk_enabled == 1
    finally:
        dispose_db_engine(engine)


def test_failed_connectivity_check_handled_safely(tmp_path: Path) -> None:
    """Verify connectivity errors return a safe failure tuple without raising."""
    missing_parent_as_file = tmp_path / "not_a_dir"
    missing_parent_as_file.write_text("occupied", encoding="utf-8")

    # Point SQLite at a path whose parent is an existing file so connection fails.
    bad_db = missing_parent_as_file / "impossible.db"
    settings = Settings(_env_file=None, database_url="sqlite:///:memory:")
    engine = create_db_engine(settings)
    dispose_db_engine(engine)

    # Swap to an engine pointing at an invalid path without mkdir failing.
    from sqlalchemy import create_engine

    bad_engine = create_engine(f"sqlite:///{bad_db.as_posix()}")
    try:
        ok, err = check_database_connectivity(bad_engine)
        assert ok is False
        assert err == "Database is temporarily unavailable."
    finally:
        bad_engine.dispose()


def test_session_rollback_on_error_and_isolation(tmp_path: Path) -> None:
    """Verify failed transactions roll back cleanly and test databases stay isolated."""
    db_a = tmp_path / "db_a.db"
    db_b = tmp_path / "db_b.db"
    engine_a = create_db_engine(
        Settings(_env_file=None, database_url=f"sqlite:///{db_a.as_posix()}")
    )
    engine_b = create_db_engine(
        Settings(_env_file=None, database_url=f"sqlite:///{db_b.as_posix()}")
    )

    try:
        with engine_a.begin() as conn:
            conn.execute(text("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)"))

        factory_a = create_session_factory(engine_a)
        session = factory_a()
        try:
            session.execute(text("INSERT INTO items (id, name) VALUES (1, 'alpha')"))
            session.rollback()
            count = session.execute(text("SELECT COUNT(*) FROM items")).scalar_one()
            assert count == 0
        finally:
            session.close()

        # Verify db_b remains completely isolated.
        with engine_b.connect() as conn:
            tables = conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table' AND name='items'")
            ).fetchall()
            assert tables == []
    finally:
        dispose_db_engine(engine_a)
        dispose_db_engine(engine_b)
