"""Shared fixtures: a test client wired to a per-test SQLite database file."""

import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian import models  # noqa: F401  (registers all tables)
from mailguardian.api.deps import get_session
from mailguardian.main import create_app

# Type alias: an async callable receiving a session, returning anything.
SessionFn = Callable[[AsyncSession], Coroutine[Any, Any, Any]]


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    """Per-test SQLite database file URL (separate connections share the file)."""
    return f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"


@pytest.fixture
def client(db_url: str) -> Iterator[TestClient]:
    """An application whose database is this test's SQLite file."""
    test_engine = create_async_engine(db_url)
    test_session_factory = async_sessionmaker(
        test_engine, class_=AsyncSession, expire_on_commit=False
    )

    asyncio.run(_create_tables(test_engine))

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with test_session_factory() as session:
            yield session

    app = create_app()
    app.dependency_overrides[get_session] = override_session

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()


async def _create_tables(engine: Any) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    await engine.dispose()


@pytest.fixture
def run_db(db_url: str) -> Callable[[SessionFn], Any]:
    """Run an async function with a fresh session on the test database.

    Lets tests seed and inspect rows directly, from their own event loop,
    while the application uses the same database file.
    """

    def _run(fn: SessionFn) -> Any:
        async def _main() -> Any:
            engine = create_async_engine(db_url)
            factory = async_sessionmaker(
                engine, class_=AsyncSession, expire_on_commit=False
            )
            try:
                async with factory() as session:
                    return await fn(session)
            finally:
                await engine.dispose()

        return asyncio.run(_main())

    return _run
