"""Database engine, session factory, and connectivity helpers for SQLite."""

from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger("db")


def create_db_engine(settings: Settings) -> Engine:
    """Create a configured SQLAlchemy engine for the configured SQLite database."""
    db_path = settings.sqlite_database_path
    if db_path is not None:
        db_path.parent.mkdir(parents=True, exist_ok=True)

    url = settings.resolved_database_url
    engine_kwargs: dict[str, Any] = {
        "connect_args": {
            "check_same_thread": False,
            "timeout": settings.database_timeout_seconds,
        },
        "pool_pre_ping": True,
    }
    if url in {"sqlite://", "sqlite:///:memory:"}:
        engine_kwargs["poolclass"] = StaticPool

    engine = create_engine(url, **engine_kwargs)
    busy_timeout_ms = max(1, int(settings.database_timeout_seconds * 1000))

    @event.listens_for(engine, "connect")
    def _configure_sqlite_connection(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
        finally:
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a synchronous SQLAlchemy session factory."""
    return sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )


def check_database_connectivity(engine: Engine) -> tuple[bool, str | None]:
    """Verify database connectivity with a lightweight SELECT 1 query."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True, None
    except (SQLAlchemyError, OSError) as exc:
        logger.error("database_connectivity_failed error_type=%s", type(exc).__name__)
        return False, "Database is temporarily unavailable."


def dispose_db_engine(engine: Engine | None) -> None:
    """Dispose of database engine connections cleanly."""
    if engine is not None:
        engine.dispose()
