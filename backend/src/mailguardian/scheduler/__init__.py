"""DB-backed task scheduler: jobs persisted in the database, run in-app.

Handlers register under a name; ``SchedulerTask`` rows schedule them. The
runner loop is started by the app lifespan when ``MG_SCHEDULER_ENABLED``
is true. Phase 1's ingestion jobs, Phase 3's ``signals.run`` state
maintenance and Phase 4's ``notifications.drain`` outbox job run here.

A task belongs to exactly one runner (#240): rows without ``node_id``
are the primary's control-plane work; rows carrying a node's id are
that node's own work, claimed only by the process running as that
node. Agents host their loop inside the milter process — there is no
API server to own it there.

A handler may return a dict, which is persisted as the task's new
payload — that is how stateful jobs (log offsets) survive restarts.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from that_depends import container_context

from mailguardian.config import get_settings
from mailguardian.models import (
    Message,
    MessageTransportEntry,
    SchedulerTask,
    UserSession,
    WebauthnChallenge,
)
from mailguardian.parsers.postfix import parse_postfix_line
from mailguardian.parsers.rspamd import parse_rspamd_line
from mailguardian.runtime import CoreContainer
from mailguardian.services import (
    alert_engine,
    digest,
    fleet,
    outbound,
    outbox,
    policy,
    retention,
    signals,
)
from mailguardian.services.notification_templates import build_outbound_message
from mailguardian.utils import utcnow

logger = logging.getLogger(__name__)

Handler = Callable[[AsyncSession, dict[str, Any]], Awaitable[dict[str, Any] | None]]

handlers: dict[str, Handler] = {}


def register(name: str) -> Callable[[Handler], Handler]:
    """Register a task handler under a name."""

    def decorator(fn: Handler) -> Handler:
        handlers[name] = fn
        return fn

    return decorator


async def run_due_tasks(
    session: AsyncSession, node_id: int | None = None
) -> int:
    """Run every enabled task this runner owns whose next run is due.

    ``node_id`` is the runner's own scope: ``None`` runs the primary's
    control-plane tasks (``node_id`` NULL), a set id runs exactly that
    node's tasks. Returns how many ran.
    """
    now = utcnow()
    query = (
        select(SchedulerTask)
        .where(SchedulerTask.enabled.is_(True))
        .where(SchedulerTask.next_run_at <= now)
        .order_by(SchedulerTask.next_run_at)
    )
    if node_id is None:
        query = query.where(SchedulerTask.node_id.is_(None))
    else:
        query = query.where(SchedulerTask.node_id == node_id)
    tasks = (await session.exec(query)).all()
    for task in tasks:
        try:
            handler = handlers.get(task.name)
            if handler is None:
                raise LookupError(f"No handler registered for task '{task.name}'")
            result = await handler(session, task.payload)
            if isinstance(result, dict):
                task.payload = result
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


async def ensure_builtin_tasks(session: AsyncSession, node_id: int | None = None) -> None:
    """Create the built-in tasks when their configuration is present.

    The primary (``node_id`` None) provisions the control-plane jobs;
    a node provisions its own: heartbeat, command poll and the local
    log tails. Both run ``node.dispatch`` — dispatch is uniform across
    the fleet, the primary included, so the console has one path.
    """
    settings = get_settings()
    # Every node reports its own state (#240).
    await ensure_task(
        session,
        "node.heartbeat",
        interval_seconds=settings.node_heartbeat_interval_seconds,
        node_id=node_id,
    )
    # Every node polls for dispatched commands (#240).
    await ensure_task(
        session,
        "node.dispatch",
        interval_seconds=settings.node_dispatch_interval_seconds,
        node_id=node_id,
    )
    if node_id is None:
        await ensure_task(session, "sessions.cleanup", interval_seconds=3600)
        # The outbox drain is unconditional: security notices are
        # always-on (#261), so their queue must always be moving (#264).
        await ensure_task(session, "notifications.drain", interval_seconds=30)
        # System checks keep their own memory (#267); notifications
        # self-gate on the catalogue policy.
        await ensure_task(
            session,
            "system.checks",
            interval_seconds=settings.notify_alert_interval_seconds,
        )
        # The fleet's connectivity watch (#240): node stamps in,
        # node.offline notices out.
        await ensure_task(
            session,
            "fleet.checks",
            interval_seconds=settings.fleet_checks_interval_seconds,
        )
        # Held mail past retention goes, records and files together (#268).
        await ensure_task(
            session,
            "quarantine.cleanup",
            interval_seconds=settings.quarantine_cleanup_interval_seconds,
        )
        # The digest sweep is cheap when the class is off (#269).
        await ensure_task(
            session,
            "quarantine.digest",
            interval_seconds=settings.notify_digest_interval_seconds,
        )
        if settings.policy_sync_enabled:
            await ensure_task(
                session,
                "policy.sync",
                interval_seconds=settings.policy_sync_interval_seconds,
            )
        if settings.geoip_enabled and settings.geoip_license_key:
            await ensure_task(
                session,
                "geoip.update",
                interval_seconds=settings.geoip_update_interval_seconds,
            )
        if settings.signals_enabled:
            await ensure_task(
                session,
                "signals.run",
                interval_seconds=settings.signals_run_interval_seconds,
            )
    # Local log tails: the primary's own when unscoped, a node's own
    # when scoped — offsets ride per row, so each host resumes where
    # it stopped.
    if settings.postfix_log_path:
        await ensure_task(
            session,
            "postfix.log_ingest",
            interval_seconds=30,
            payload={"path": settings.postfix_log_path, "offset": 0},
            node_id=node_id,
        )
    if settings.rspamd_log_path:
        await ensure_task(
            session,
            "rspamd.log_ingest",
            interval_seconds=30,
            payload={"path": settings.rspamd_log_path, "offset": 0},
            node_id=node_id,
        )


async def ensure_task(
    session: AsyncSession,
    name: str,
    *,
    interval_seconds: int,
    payload: dict[str, Any] | None = None,
    node_id: int | None = None,
) -> SchedulerTask:
    """Return the named task, creating it when missing.

    A task is identified by (name, node_id): the same handler may run
    on several nodes, one row each (#240).
    """
    query = select(SchedulerTask).where(SchedulerTask.name == name)
    if node_id is None:
        query = query.where(SchedulerTask.node_id.is_(None))
    else:
        query = query.where(SchedulerTask.node_id == node_id)
    task = (await session.exec(query)).first()
    if task is None:
        task = SchedulerTask(
            name=name,
            interval_seconds=interval_seconds,
            payload=payload or {},
            node_id=node_id,
        )
        session.add(task)
        await session.commit()
        await session.refresh(task)
    return task


async def _runner_loop(tick_seconds: int, node_id: int | None = None) -> None:
    while True:
        try:
            async with container_context(CoreContainer):
                session = await CoreContainer.db_session()
                await run_due_tasks(session, node_id)
        except Exception:  # noqa: BLE001 — the loop must survive DB outages
            logger.exception("Scheduler tick failed")
            _watchdog["failures"] += 1
            now = utcnow()
            if (
                _watchdog["failures"] >= 2
                and _watchdog["alerted_at"] is None
            ):
                _watchdog["alerted_at"] = now
                await _database_watchdog_alert("started")
        else:
            if _watchdog["alerted_at"] is not None:
                _watchdog["alerted_at"] = None
                await _database_watchdog_alert("recovered")
            _watchdog["failures"] = 0
        await asyncio.sleep(tick_seconds)


# In-process memory for the database watchdog (#267): when the
# scheduler itself cannot reach the database, the outbox is gone with
# it, so the watchdog sends directly through the critical transport
# and keeps its own cooldown. Recipients must come from configuration
# — the database holding the admin list is the thing that is down.
_watchdog: dict[str, Any] = {"failures": 0, "alerted_at": None}


async def _database_watchdog_alert(state: str) -> None:
    """The last-resort database alert: direct, configured, best-effort."""
    settings = get_settings()
    if not settings.notify_critical_transport or not settings.notify_admin_recipients:
        return
    check = alert_engine.CHECKS["database"]
    context = alert_engine.SystemAlertContext(
        title=check.title,
        impact=check.impact,
        state=state,  # type: ignore[arg-type]
        when=utcnow(),
        reminder_hours=settings.notify_alert_reminder_hours,
    )
    try:
        message = build_outbound_message(
            "system.alert", context, list(settings.notify_admin_recipients), settings
        )
        await outbound.TRANSPORTS[
            settings.notify_critical_transport or ""
        ].send(settings, message)
        logger.warning("Database watchdog sent a %s alert", state)
    except Exception:  # noqa: BLE001 — last resort by definition
        logger.warning("Database watchdog alert failed", exc_info=True)


def start_runner(
    tick_seconds: int, node_id: int | None = None
) -> asyncio.Task[None]:
    """Start the background runner loop; returns the task for cancellation.

    ``node_id`` scopes the loop to one runner's own tasks (#240): the
    primary's loops leave node rows alone, an agent's loop claims
    exactly its node's.
    """
    return asyncio.create_task(_runner_loop(tick_seconds, node_id))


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


@register("policy.sync")
async def policy_sync(
    session: AsyncSession, _payload: dict[str, Any]
) -> dict[str, Any]:
    """Re-render the DB policy into the Redis hashes Rspamd enforces.

    The self-heal behind the live maps: after a Redis flush or an
    outage during a list mutation, the next run makes Redis match the
    database again. The summary is persisted as the task payload.
    """
    redis = await CoreContainer.redis_client()
    try:
        summary = await policy.sync_policy(session, redis)
    finally:
        await redis.aclose()
    return {"last_summary": summary}


@register("geoip.update")
async def geoip_update(
    _session: AsyncSession, payload: dict[str, Any]
) -> dict[str, Any]:
    """Refresh the local GeoLite2 Country database (#235).

    Only the download talks to the network; lookups stay on-disk. The
    refresh timestamp is persisted as the task payload.
    """
    service = await CoreContainer.geoip_service()
    path = await service.download()
    return {**payload, "last_download": utcnow().isoformat(), "db_path": str(path)}


@register("notifications.drain")
async def notifications_drain(
    session: AsyncSession, _payload: dict[str, Any]
) -> dict[str, Any]:
    """Send due pending notifications through the transport (#264).

    Retries with backoff, rate-limited per run, deduped so an outage
    recovers with one current notice instead of the backlog. The
    summary is persisted as the task payload.
    """
    return {"last_summary": await outbox.drain(session, get_settings())}


@register("system.checks")
async def system_checks(
    session: AsyncSession, payload: dict[str, Any]
) -> dict[str, Any]:
    """Probe the mail core and maintain alert state (#267).

    Services, queue, disk and database — with confirmation damping,
    one-thread notifications, reminders, acknowledgement and snooze.
    The summary is persisted as the task payload.
    """
    settings = get_settings()
    controller = await CoreContainer.rspamd_controller_client()
    redis = await CoreContainer.redis_client()
    try:
        summary = await alert_engine.run_checks(
            session, settings, rspamd=controller, redis=redis
        )
    finally:
        await controller.aclose()
        await redis.aclose()
    return {**payload, "last_summary": summary}


@register("quarantine.cleanup")
async def quarantine_cleanup(
    session: AsyncSession, payload: dict[str, Any]
) -> dict[str, Any]:
    """Delete held messages past retention (#268).

    Unreleased quarantined messages only — released and delivered mail
    is never touched — with their child records and stored files, and
    one audit entry per run. The summary is persisted as the payload.
    """
    return {
        **payload,
        "last_summary": await retention.cleanup_expired(session, get_settings()),
    }


@register("quarantine.digest")
async def quarantine_digest(
    session: AsyncSession, payload: dict[str, Any]
) -> dict[str, Any]:
    """Send every due quarantine digest (#269).

    Per-user frequency resolved live from the database, only when
    something new was held — no empty digests. The summary is
    persisted as the task payload.
    """
    return {**payload, "last_summary": await digest.run_digests(session, get_settings())}


@register("signals.run")
async def signals_run(
    session: AsyncSession, payload: dict[str, Any]
) -> dict[str, Any]:
    """Maintain the Signal Engine's consult state (#237).

    Consumes message metadata from Postgres: refreshes the metric
    threshold snapshot from the controller (best-effort), folds newly
    registered messages into sender trust and prunes stale trust rows.
    The milter reads that state in-line at decision time; the cursor
    rides in the task payload like the log-ingestion offsets.
    """
    controller = await CoreContainer.rspamd_controller_client()
    try:
        return await signals.maintain_state(
            session,
            payload,
            controller=controller,
            settings=get_settings(),
        )
    finally:
        await controller.aclose()


@register("node.heartbeat")
async def node_heartbeat(
    session: AsyncSession, _payload: dict[str, Any]
) -> dict[str, Any]:
    """Report this node's state to the fleet (#240).

    The node's own snapshot — services, queue, disk, load — lands on
    its node row with a fresh last_seen_at stamp. The summary is
    persisted as the task payload.
    """
    settings = get_settings()
    controller = await CoreContainer.rspamd_controller_client()
    redis = await CoreContainer.redis_client()
    try:
        return await fleet.heartbeat(
            session, settings, rspamd=controller, redis=redis
        )
    finally:
        await controller.aclose()
        await redis.aclose()


@register("node.dispatch")
async def node_dispatch(
    session: AsyncSession, _payload: dict[str, Any]
) -> dict[str, Any]:
    """Claim and run the commands queued for this node (#240).

    The console writes node_commands rows; this poll executes them
    through the host-command seam. The summary is persisted as the
    task payload.
    """
    settings = get_settings()
    redis = await CoreContainer.redis_client()
    try:
        return await fleet.poll_commands(session, settings, redis=redis)
    finally:
        await redis.aclose()


@register("fleet.checks")
async def fleet_checks(
    session: AsyncSession, payload: dict[str, Any]
) -> dict[str, Any]:
    """Watch the fleet's connectivity (#240).

    Every enabled agent's last_seen_at against the grace period: a
    node going silent raises the node.offline notice, its recovery
    clears it — one mail each way, through the outbox. The summary is
    persisted as the task payload.
    """
    return {
        **payload,
        "last_summary": await fleet.evaluate_nodes(session, get_settings()),
    }


async def _read_new_lines(path: Path, offset: int) -> tuple[list[str], int]:
    """Read complete new lines from ``path`` past ``offset``.

    Returns the lines and the new offset. Handles rotation by resetting
    when the file shrank.
    """
    try:
        size = path.stat().st_size
    except OSError:
        return [], offset
    if size < offset:
        offset = 0
    data = b""
    with path.open("rb") as handle:
        handle.seek(offset)
        data = handle.read()
    last_newline = data.rfind(b"\n")
    if last_newline == -1:
        return [], offset
    lines = data[: last_newline + 1].decode(errors="replace").splitlines()
    return lines, offset + last_newline + 1


@register("postfix.log_ingest")
async def postfix_log_ingest(
    session: AsyncSession, payload: dict[str, Any]
) -> dict[str, Any]:
    """Tail the Postfix log into the Transport Log from the last offset."""
    path = Path(str(payload.get("path", "")))
    offset = int(payload.get("offset", 0))
    lines, new_offset = await _read_new_lines(path, offset)

    for line in lines:
        event = parse_postfix_line(line)
        if event is None:
            continue
        message_id = None
        if event.queue_id:
            message = (
                await session.exec(
                    select(Message).where(Message.postfix_queue_id == event.queue_id)
                )
            ).first()
            message_id = message.id if message else None
        session.add(
            MessageTransportEntry(
                message_id=message_id,
                postfix_queue_id=event.queue_id,
                occurred_at=event.occurred_at,
                event=event.event,
                detail=event.detail,
            )
        )
    await session.commit()
    return {**payload, "offset": new_offset}


@register("rspamd.log_ingest")
async def rspamd_log_ingest(
    session: AsyncSession, payload: dict[str, Any]
) -> dict[str, Any]:
    """Tail the Rspamd log, annotating messages bypassed by the milter."""
    path = Path(str(payload.get("path", "")))
    offset = int(payload.get("offset", 0))
    lines, new_offset = await _read_new_lines(path, offset)

    for line in lines:
        event = parse_rspamd_line(line)
        if event is None:
            continue
        message = (
            await session.exec(
                select(Message).where(Message.postfix_queue_id == event.queue_id)
            )
        ).first()
        if message is None or message.scanned:
            continue
        message.scanned = True
        message.score = event.score
        session.add(message)
    await session.commit()
    return {**payload, "offset": new_offset}
