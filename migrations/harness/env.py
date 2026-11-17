"""Independent PostgreSQL migration environment for Harness storage."""

import asyncio
import os

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.harness.session.storage.schema import metadata


config = context.config


def database_url() -> str:
    value = os.environ.get("HARNESS_DATABASE_URL") or config.get_main_option("sqlalchemy.url")
    if not value or make_url(value).drivername != "postgresql+asyncpg":
        raise ValueError("HARNESS_DATABASE_URL must use postgresql+asyncpg://")
    return value


def run_with_connection(connection: Connection) -> None:
    if connection.dialect.name != "postgresql":
        raise ValueError("Harness migrations require PostgreSQL")
    context.configure(
        connection=connection, target_metadata=metadata, compare_type=True,
        version_table="harness_alembic_version",
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = create_async_engine(database_url(), poolclass=pool.NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_with_connection)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(
        url=database_url(), target_metadata=metadata, literal_binds=True,
        dialect_opts={"paramstyle": "named"}, version_table="harness_alembic_version",
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()
elif config.attributes.get("connection") is not None:
    # Enables migrations on an explicitly injected connection, including tests
    # inside an existing asyncio event loop, without nested asyncio.run().
    run_with_connection(config.attributes["connection"])
else:
    asyncio.run(run_online())
