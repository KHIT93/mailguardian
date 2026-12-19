"""Shared fixtures: a test client wired to an in-memory SQLite database."""

from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.api.deps import get_session
from mailguardian.main import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    """An application whose database is an in-memory SQLite instance."""
    test_engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
    )
    test_session_factory = async_sessionmaker(
        test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    tables_created = False

    async def override_session() -> AsyncIterator[AsyncSession]:
        # Create tables lazily inside the server's event loop.
        nonlocal tables_created
        if not tables_created:
            async with test_engine.begin() as conn:
                await conn.run_sync(SQLModel.metadata.create_all)
            tables_created = True
        async with test_session_factory() as session:
            yield session

    app = create_app()
    app.dependency_overrides[get_session] = override_session

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
