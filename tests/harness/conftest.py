"""Real PostgreSQL fixtures; no substitute backend or shared business schema."""

import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.harness.session.storage.postgres import PostgresSessionStore


PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def anyio_backend():
    return "asyncio"


def run_migration(connection, target="head", *, downgrade=False):
    config = Config(str(PROJECT_ROOT / "alembic-harness.ini"))
    config.attributes["connection"] = connection
    operation = command.downgrade if downgrade else command.upgrade
    operation(config, target)


@pytest.fixture
async def postgres_engine():
    url = os.environ.get("HARNESS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("real PostgreSQL not configured: set HARNESS_TEST_DATABASE_URL")
    if make_url(url).drivername != "postgresql+asyncpg":
        pytest.fail("HARNESS_TEST_DATABASE_URL must use postgresql+asyncpg://")

    # Only this generated schema is created/dropped. Never migrate public or
    # assume the provided database is empty. NullPool avoids loop-bound pooling.
    schema = f"harness_test_{uuid4().hex}"
    admin = create_async_engine(url, poolclass=NullPool)
    engine = create_async_engine(
        url, poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    created = False
    try:
        async with admin.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        created = True
        async with engine.begin() as connection:
            await connection.run_sync(run_migration)
        yield engine
    finally:
        await engine.dispose()
        try:
            if created:
                async with admin.begin() as connection:
                    await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        finally:
            await admin.dispose()


@pytest.fixture
def postgres_store(postgres_engine):
    return PostgresSessionStore(postgres_engine)
