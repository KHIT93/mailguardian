"""Alembic migration environment.

The database URL is taken from application settings (``MG_DATABASE_*``
component variables or a ``backend/.env`` file; a complete
``MG_DATABASE_URL`` wins over the components) so migrations always
target the same database as the application.
"""

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlmodel import SQLModel

from mailguardian import models  # noqa: F401  (registers all tables)
from mailguardian.config import get_settings

config = context.config

if config.config_file_name is not None:
    # Escape % for configparser interpolation; credentials are URL-quoted
    # and may legitimately contain %xx sequences.
    config.set_main_option(
        "sqlalchemy.url", get_settings().sqlalchemy_url.replace("%", "%%")
    )

target_metadata = SQLModel.metadata


def run_migrations_offline() -> None:
    """Run migrations without a live DB connection (emit SQL to script)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live database."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
