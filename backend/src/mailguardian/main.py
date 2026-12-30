"""FastAPI application factory."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from that_depends import container_context
from that_depends.providers import DIContextMiddleware

from mailguardian import __version__
from mailguardian.api.v1 import api_router
from mailguardian.config import get_settings
from mailguardian.logging import configure_logging
from mailguardian.runtime import CoreContainer, session_factory_engine
from mailguardian.scheduler import ensure_builtin_tasks, start_runner
from mailguardian.services import fleet

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Run the scheduler while the app is up; release connections on shutdown.

    The primary runs the control-plane tasks (``node_id`` NULL); an
    agent role scopes the loop to its own node's work and refuses to
    start unless its node row exists and is enabled (#240).
    """
    settings = get_settings()
    runner_task: asyncio.Task[None] | None = None
    node_id: int | None = None
    if settings.scheduler_enabled:
        try:
            async with container_context(CoreContainer):
                session = await CoreContainer.db_session()
                own = await fleet.ensure_own_node(session, settings)
                node_id = own.id if settings.node_role == "agent" else None
                await ensure_builtin_tasks(session, node_id)
        except fleet.NodeRegistrationError as exc:
            # The deliberate gate: fleet membership is granted on the
            # primary, not assumed by whoever holds the credentials.
            logger.error("Refusing to start: %s", exc)
            raise SystemExit(1) from exc
        except Exception:  # noqa: BLE001 — boot even when the DB is down
            logger.warning("Could not provision built-in scheduler tasks", exc_info=True)
        runner_task = start_runner(settings.scheduler_tick_seconds, node_id)
    yield
    if runner_task is not None:
        runner_task.cancel()
    await session_factory_engine(await CoreContainer.session_factory()).dispose()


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
    # Request-scoped contexts for the container's ContextResources.
    app.add_middleware(DIContextMiddleware, CoreContainer)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


# Unified logging before the app is built: uvicorn configures its own
# loggers at server startup and then imports this module, so this runs
# last and takes over — uvicorn's startup banner and access logs flow
# through the same handler and format as every application line.
configure_logging()

app = create_app()
