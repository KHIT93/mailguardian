"""Shared fixtures: a test client wired to a per-test SQLite database file."""

import asyncio
import fnmatch
import os
import sys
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
from mailguardian.api.deps import get_redis_client  # noqa: E402
from mailguardian.config import Settings  # noqa: E402
from mailguardian.logging import configure_logging  # noqa: E402
from mailguardian.main import create_app  # noqa: E402
from mailguardian.runtime import CoreContainer  # noqa: E402

# Type alias: an async callable receiving a session, returning anything.
SessionFn = Callable[[AsyncSession], Coroutine[Any, Any, Any]]


class FakePipeline:
    """Queued commands applied on execute, like a Redis transaction."""

    def __init__(self, redis: "FakeRedis") -> None:
        self._redis = redis
        self._ops: list[tuple] = []

    def delete(self, *names: str) -> "FakePipeline":
        self._ops.append(("delete", names))
        return self

    def hset(self, name: str, mapping: dict[str, str]) -> "FakePipeline":
        self._ops.append(("hset", name, mapping))
        return self

    def set(self, name: str, value: str) -> "FakePipeline":
        self._ops.append(("set", name, value))
        return self

    async def execute(self) -> None:
        for op in self._ops:
            if op[0] == "delete":
                for name in op[1]:
                    self._redis.hashes.pop(name, None)
                    self._redis.strings.pop(name, None)
            elif op[0] == "hset":
                self._redis.hashes.setdefault(op[1], {}).update(op[2])
            else:
                self._redis.strings[op[1]] = op[2]


class FakeRedis:
    """In-memory stand-in for redis.asyncio.Redis (hash + string keys)."""

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.strings: dict[str, str] = {}

    async def aclose(self) -> None:
        return None

    def scan_iter(self, match: str) -> AsyncIterator[str]:
        async def _gen() -> AsyncIterator[str]:
            for key in list(self.hashes) + list(self.strings):
                if fnmatch.fnmatch(key, match):
                    yield key

        return _gen()

    def pipeline(self, transaction: bool = True) -> FakePipeline:
        return FakePipeline(self)

    async def hgetall(self, name: str) -> dict[str, str]:
        return dict(self.hashes.get(name, {}))

    async def get(self, name: str) -> str | None:
        return self.strings.get(name)

    async def ping(self) -> bool:
        return True

    async def info(self, section: str = "server") -> dict[str, str]:
        return {"redis_version": "8.2.0"}


@pytest.fixture
def fake_redis() -> FakeRedis:
    """A fresh in-memory Redis for one test."""
    return FakeRedis()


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
def client(db_url: str, fake_redis: FakeRedis) -> Iterator[TestClient]:
    """An application whose database is this test's SQLite file.

    The Redis dependency is the test's in-memory fake, so live policy
    syncs in API tests are observable and never touch a real server.
    """
    test_engine = create_async_engine(db_url)
    test_session_factory = async_sessionmaker(
        test_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with test_session_factory() as session:
            yield session

    async def override_redis() -> AsyncIterator[FakeRedis]:
        yield fake_redis

    app = create_app()
    app.dependency_overrides[CoreContainer.db_session] = override_session
    app.dependency_overrides[get_redis_client] = override_redis

    with TestClient(app) as test_client:
        yield test_client
        # Release pooled connections before the portal's event loop closes;
        # otherwise PostgreSQL tests leak a connection per test.
        assert test_client.portal is not None
        test_client.portal.call(test_engine.dispose)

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


@pytest.fixture(autouse=True)
def _stable_logging() -> Iterator[None]:
    """Point logging back at real stdout after every test.

    The mgctl callback, for one, attaches the root handler to the
    CliRunner's per-invocation buffer; leaving it there would swallow
    (or crash on) every later record. Console format, INFO level, no
    .env — the deterministic baseline for the next test.
    """
    yield
    configure_logging(settings=Settings(_env_file=None), stream=sys.stdout)
