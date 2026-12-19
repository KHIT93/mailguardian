"""DB-backed task scheduler: jobs persisted in the database, run in-app.

Handlers register under a name; ``SchedulerTask`` rows schedule them. The
runner loop is started by the app lifespan when ``MG_SCHEDULER_ENABLED``
is true. Phase 1's ingestion jobs and Phase 3's Signal runs plug in here.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.db import session_factory
from mailguardian.models import SchedulerTask, UserSession, WebauthnChallenge
from mailguardian.utils import utcnow

logger = logging.getLogger(__name__)

Handler = Callable[[AsyncSession, dict[str, Any]], Awaitable[None]]

handlers: dict[str, Handler] = {}


def register(name: str) -> Callable[[Handler], Handler]:
    """Register a task handler under a name."""

    def decorator(fn: Handler) -> Handler:
        handlers[name] = fn
        return fn

    return decorator


async def run_due_tasks(session: AsyncSession) -> int:
    """Run every enabled task whose next run is due; return how many ran."""
    now = utcnow()
    tasks = (
        await session.exec(
            select(SchedulerTask)
            .where(SchedulerTask.enabled.is_(True))
            .where(SchedulerTask.next_run_at <= now)
            .order_by(SchedulerTask.next_run_at)
        )
    ).all()
    for task in tasks:
        try:
            handler = handlers.get(task.name)
            if handler is None:
                raise LookupError(f"No handler registered for task '{task.name}'")
            await handler(session, task.payload)
        except Exception as exc:  # noqa: BLE001 — one bad task must not stop the rest
            task.last_status = "error"
            task.last_error = str(exc)
            logger.warning("Task %s failed: %s", task.name, exc)
        else:
            task.last_status = "ok"
            task.last_error = None
        task.last_run_at = now
        task.next_run_at = utcnow() + timedelta(seconds=task.interval_seconds)
        session.add(task)
    await session.commit()
    return len(tasks)


async def _runner_loop(tick_seconds: int) -> None:
    while True:
        try:
            async with session_factory() as session:
                await run_due_tasks(session)
        except Exception:  # noqa: BLE001 — the loop must survive DB outages
            logger.exception("Scheduler tick failed")
        await asyncio.sleep(tick_seconds)


def start_runner(tick_seconds: int) -> asyncio.Task[None]:
    """Start the background runner loop; returns the task for cancellation."""
    return asyncio.create_task(_runner_loop(tick_seconds))


@register("sessions.cleanup")
async def sessions_cleanup(session: AsyncSession, _payload: dict[str, Any]) -> None:
    """Purge expired and revoked sessions and stale WebAuthn challenges."""
    now = utcnow()
    expired = (
        await session.exec(select(UserSession).where(UserSession.expires_at <= now))
    ).all()
    for user_session in expired:
        await session.delete(user_session)
    revoked = (
        await session.exec(
            select(UserSession).where(UserSession.revoked_at.is_not(None))
        )
    ).all()
    for user_session in revoked:
        await session.delete(user_session)
    stale = (
        await session.exec(
            select(WebauthnChallenge).where(WebauthnChallenge.expires_at <= now)
        )
    ).all()
    for challenge in stale:
        await session.delete(challenge)
