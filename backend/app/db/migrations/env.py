"""Alembic migration environment configured from SignalSense AI application settings."""

from logging.config import fileConfig

from alembic import context
from app.core.config import get_settings
from app.db.base import Base
from app.models import analysis as _analysis_models  # noqa: F401
from app.models import audit as _audit_models  # noqa: F401
from app.models import cost as _cost_models  # noqa: F401
from app.models import evaluation as _evaluation_models  # noqa: F401
from app.models import governor as _governor_models  # noqa: F401
from app.models import incident as _incident_models  # noqa: F401
from app.models import policy as _policy_models  # noqa: F401
from app.models import pricing as _pricing_models  # noqa: F401
from app.models import recommendation as _recommendation_models  # noqa: F401
from sqlalchemy import engine_from_config, pool

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_database_url() -> str:
    """Resolve the database URL from central application settings."""
    settings = get_settings()
    if settings.sqlite_database_path is not None:
        settings.sqlite_database_path.parent.mkdir(parents=True, exist_ok=True)
    return settings.resolved_database_url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_database_url()

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
