"""FastAPI application factory."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from mailguardian import __version__
from mailguardian.api.v1 import api_router
from mailguardian.config import get_settings
from mailguardian.db import engine, session_factory
from mailguardian.scheduler import start_runner


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Run the scheduler while the app is up; release connections on shutdown."""
    settings = get_settings()
    runner_task: asyncio.Task[None] | None = None
    if settings.scheduler_enabled:
        from mailguardian.scheduler import ensure_builtin_tasks

        try:
            async with session_factory() as session:
                await ensure_builtin_tasks(session)
        except Exception:  # noqa: BLE001 — boot even when the DB is down
            logging.getLogger(__name__).warning(
                "Could not provision built-in scheduler tasks", exc_info=True
            )
        runner_task = start_runner(settings.scheduler_tick_seconds)
    yield
    if runner_task is not None:
        runner_task.cancel()
    await engine.dispose()


def create_app() -> FastAPI:
    """Build the FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
