"""Shared fixtures: a test client wired to a per-test SQLite database file."""

import asyncio
import os
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

# The background scheduler loop is exercised directly in scheduler tests.
os.environ.setdefault("MG_SCHEDULER_ENABLED", "false")

from mailguardian import models  # noqa: F401,E402  (registers all tables)
from mailguardian.main import create_app  # noqa: E402
from mailguardian.runtime import CoreContainer  # noqa: E402

# Type alias: an async callable receiving a session, returning anything.
SessionFn = Callable[[AsyncSession], Coroutine[Any, Any, Any]]


async def _create_tables(db_url: str) -> None:
    engine = create_async_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    await engine.dispose()


async def _recreate_schema(db_url: str) -> None:
    """Clean slate for shared-database mode (PostgreSQL in CI)."""
    engine = create_async_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.drop_all)
        await conn.run_sync(SQLModel.metadata.create_all)
    await engine.dispose()


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    """Per-test database URL with all tables created.

    Defaults to a per-test SQLite file. Set ``MG_TEST_DATABASE_URL`` to
    run the entire suite against one PostgreSQL database (each test
    drops and recreates the schema) — that is what CI does, so every
    test exercises production dialect semantics.
    """
    override = os.environ.get("MG_TEST_DATABASE_URL")
    if override:
        asyncio.run(_recreate_schema(override))
        return override
    url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    asyncio.run(_create_tables(url))
    return url


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    """An application whose database is this test's SQLite file."""
    test_engine = create_async_engine(db_url)
    test_session_factory = async_sessionmaker(
        test_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with test_session_factory() as session:
            yield session

    app = create_app()
    app.dependency_overrides[CoreContainer.db_session] = override_session

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()


@pytest.fixture
def run_db(db_url: str) -> Callable[[SessionFn], Any]:
    """Run an async function with a fresh session on the test database.

    The session commits afterwards, so seeding functions can simply add
    objects and return.
    """

    def _run(fn: SessionFn) -> Any:
        async def _main() -> Any:
            engine = create_async_engine(db_url)
            factory = async_sessionmaker(
                engine, class_=AsyncSession, expire_on_commit=False
            )
            try:
                async with factory() as session:
                    result = await fn(session)
                    await session.commit()
                    return result
            finally:
                await engine.dispose()

        return asyncio.run(_main())

    return _run
