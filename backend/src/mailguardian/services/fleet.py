"""The fleet layer (#240): one binary, two roles, one database.

The primary owns the console, the control-plane scheduler tasks and
the database. An agent is the same binary scoped down to its own node:
it serves the milter, tails its own logs, and runs exactly the tasks
its node row claims (heartbeat, command poll). The database is the
bus, per the issue's design — metadata flows up as node state, work
flows down as dispatched commands.

- **Heartbeat** (:func:`heartbeat`): the node's own snapshot —
  services, queue, disk, load — written to its node row with a
  ``last_seen_at`` stamp. The console reads it; the primary's
  ``fleet.checks`` task watches it.
- **Offline watch** (:func:`evaluate_nodes`): an enabled agent silent
  past the grace period goes offline — one ``node.offline`` notice
  through the outbox (#261 staged the class), one more when it comes
  back. State lives on the node row, so a primary restart never
  re-announces an old outage.
- **Command dispatch** (:func:`poll_commands`): the primary's console
  writes ``node_commands`` rows; each node claims its own on the next
  poll and runs them through the same host-command seam the local
  Dashboard uses (#232). Queue actions and forcing the policy
  re-render — nothing that restarts a service, deliberately.
"""

import logging
import os
import shutil
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian import __version__
from mailguardian.config import Settings
from mailguardian.models import Node
from mailguardian.models.node_command import STATUS_PENDING, NodeCommand
from mailguardian.runtime import CoreContainer
from mailguardian.services import outbox, policy, system
from mailguardian.services.notification_templates import NodeOfflineContext
from mailguardian.services.security_notices import admin_recipients
from mailguardian.utils import as_aware, utcnow

logger = logging.getLogger(__name__)

# The heartbeat's queue snapshot carries at most this many entries —
# the console's per-node queue browser works from it, and a melting
# queue must not turn the report into a multi-megabyte row.
QUEUE_ENTRY_CAP = 100

# The commands a node will execute, by name. Queue actions reuse the
# Dashboard's postsuper flags; the policy re-render reuses the same
# renderer the primary's policy.sync task runs.
COMMANDS: tuple[str, ...] = (
    "queue.delete",
    "queue.hold",
    "queue.release",
    "queue.requeue",
    "policy.sync",
)


class NodeRegistrationError(RuntimeError):
    """This process cannot run as its configured node."""


def own_hostname(settings: Settings) -> str:
    """The fleet name for this machine: configured, or the host's own."""
    return settings.node_name.strip() or socket.gethostname()


async def ensure_own_node(session: AsyncSession, settings: Settings) -> Node:
    """Resolve this process's own node row, creating it on a primary.

    A primary upserts its row — the console's home node always
    exists. An agent must have been registered on the primary first
    (and not be disabled): fleet membership stays a deliberate act,
    and ``enabled`` is the retire switch, so a disabled or unknown
    node refuses to run with an actionable message instead of quietly
    serving mail nobody watches.
    """
    hostname = own_hostname(settings)
    node = (
        await session.exec(select(Node).where(Node.hostname == hostname))
    ).first()
    if settings.node_role == "agent":
        if node is None:
            raise NodeRegistrationError(
                f"No node row for hostname '{hostname}'. Register it on the "
                "primary first (mgctl nodes create <hostname> --kind agent) "
                "and make sure it is enabled."
            )
        if not node.enabled:
            raise NodeRegistrationError(
                f"Node '{hostname}' is disabled. Re-enable it on the primary "
                "to let this agent run."
            )
        return node
    if node is None:
        node = Node(hostname=hostname, kind="primary", version=__version__)
        session.add(node)
        await session.commit()
        await session.refresh(node)
    return node


async def collect_report(
    settings: Settings,
    *,
    rspamd: Any = None,
    redis: Any = None,
) -> dict[str, Any]:
    """This node's snapshot: services, queue, disk and load.

    Probes that cannot run at all — no systemd, no clamscan — report
    ``up=None``; an install without a component says so instead of
    pretending it is down. Rspamd and Redis are probed through the
    clients the caller passes, exactly like the alert engine (#267).
    """

    async def service_state(
        *, up: bool | None, version: str | None = None
    ) -> dict[str, Any]:
        return {"up": up, "version": version}

    services: dict[str, dict[str, Any]] = {}
    postfix_up = await system.systemd_service_active(
        settings.systemctl_path, "postfix"
    )
    if postfix_up is not None:
        services["postfix"] = await service_state(
            up=postfix_up,
            version=await system.command_version(
                [settings.postconf_path, "-h", "mail_version"]
            ),
        )
    if rspamd is not None:
        try:
            up = bool(await rspamd.ping())
            stat = await rspamd.stat() if up else None
            services["rspamd"] = await service_state(
                up=up, version=stat.version if stat else None
            )
        except Exception:  # noqa: BLE001 — any failure means down
            services["rspamd"] = await service_state(up=False)
    if redis is not None:
        try:
            await redis.ping()
            info = await redis.info("server")
            services["redis"] = await service_state(
                up=True, version=str(info.get("redis_version"))
            )
        except Exception:  # noqa: BLE001
            services["redis"] = await service_state(up=False)
    clamav_version = await system.command_version(
        [settings.clamscan_path, "--version"]
    )
    if clamav_version is not None:
        services["clamav"] = await service_state(up=True, version=clamav_version)

    queue: dict[str, Any] = {"depth": 0, "oldest_age_minutes": None, "entries": []}
    result = await system.run_command([settings.postqueue_path, "-j"])
    if result is not None and result.code == 0:
        entries = system.parse_queue(result.output)
        oldest = system.oldest_queue_arrival(entries)
        queue = {
            "depth": len(entries),
            "oldest_age_minutes": (
                (datetime.now(UTC) - oldest).total_seconds() / 60
                if oldest is not None
                else None
            ),
            "entries": entries[:QUEUE_ENTRY_CAP],
        }

    store = Path(settings.message_store_dir).resolve()
    usage = shutil.disk_usage(store)

    load_1, load_5, load_15 = os.getloadavg()
    return {
        "backend_version": __version__,
        "services": services,
        "queue": queue,
        "disk_percent": round(usage.used * 100 / usage.total, 1),
        "load": {"1": load_1, "5": load_5, "15": load_15},
    }


async def heartbeat(
    session: AsyncSession,
    settings: Settings,
    *,
    rspamd: Any = None,
    redis: Any = None,
) -> dict[str, Any]:
    """Write this node's report and stamp it seen.

    The scheduler's ``node.heartbeat`` task on every node — the
    console's freshness and the offline watch both read the stamp.
    """
    node = await ensure_own_node(session, settings)
    report = await collect_report(settings, rspamd=rspamd, redis=redis)
    now = utcnow()
    node.last_report = report
    node.last_seen_at = now
    node.version = __version__
    session.add(node)
    await session.commit()
    return {
        "last_seen": now.isoformat(),
        "queue_depth": report["queue"]["depth"],
    }


async def evaluate_nodes(
    session: AsyncSession,
    settings: Settings,
) -> dict[str, Any]:
    """Watch every enabled agent's stamp; announce offline and recovery.

    The primary's ``fleet.checks`` task. A node never seen is silent
    like any other; a node registered moments ago has not had its
    chance yet, so the grace period runs from ``last_seen_at`` — or
    from ``created_at`` while the first heartbeat has not landed.
    """
    now = utcnow()
    grace = timedelta(seconds=settings.node_offline_after_seconds)
    nodes = (
        await session.exec(
            select(Node)
            .where(Node.kind == "agent")
            .where(Node.enabled.is_(True))  # type: ignore[attr-defined]
            .order_by(Node.id)
        )
    ).all()

    went_offline: list[str] = []
    recovered: list[str] = []
    for node in nodes:
        reference = node.last_seen_at or node.created_at
        silent = as_aware(reference) <= now - grace
        if silent and not node.offline:
            node.offline = True
            session.add(node)
            went_offline.append(node.hostname)
            await _notify_node_state(
                session,
                settings,
                node=node,
                state="offline",
                last_seen=as_aware(node.last_seen_at) if node.last_seen_at else None,
                now=now,
            )
        elif not silent and node.offline:
            node.offline = False
            session.add(node)
            recovered.append(node.hostname)
            await _notify_node_state(
                session,
                settings,
                node=node,
                state="recovered",
                last_seen=as_aware(node.last_seen_at) if node.last_seen_at else None,
                now=now,
            )
    await session.commit()
    return {"offline": went_offline, "recovered": recovered}


async def _notify_node_state(
    session: AsyncSession,
    settings: Settings,
    *,
    node: Node,
    state: str,
    last_seen: datetime | None,
    now: datetime,
) -> list[Any]:
    """One node.offline notice per transition, through the outbox.

    Offline and recovered share the node's dedupe thread (#264): an
    outbox backlog recovers with the newest state, never a replay of
    the whole outage. The class is toggleable (#261) — enqueue no-ops
    when it is switched off.
    """
    context = NodeOfflineContext(
        node=node.hostname, state=state, when=now, last_seen=last_seen  # type: ignore[arg-type]
    )
    recipients = await admin_recipients(session, settings)
    if not recipients:
        return []
    return await outbox.enqueue(
        session,
        settings,
        notification_class="node.offline",
        context=context,
        recipients=recipients,
        dedupe_key=f"node.offline:{node.uuid}",
    )


async def poll_commands(
    session: AsyncSession,
    settings: Settings,
    *,
    redis: Any = None,
) -> dict[str, Any]:
    """Claim and run this node's pending commands.

    The scheduler's ``node.dispatch`` task. Each row is claimed, run
    through the host-command seam, and finished with either its output
    or the actionable failure — the console reads the row back.
    """
    node = await ensure_own_node(session, settings)
    now = utcnow()
    pending = (
        await session.exec(
            select(NodeCommand)
            .where(NodeCommand.node_id == node.id)
            .where(NodeCommand.status == STATUS_PENDING)
            .order_by(NodeCommand.id)
        )
    ).all()

    executed = 0
    failed = 0
    for command in pending:
        command.claimed_at = now
        session.add(command)
        try:
            result = await _execute_command(session, settings, command, redis=redis)
        except Exception as exc:  # noqa: BLE001 — one command never stops the rest
            command.status = "error"
            command.error = str(exc)
            failed += 1
            logger.warning(
                "Node command %s (%s) failed: %s",
                command.uuid,
                command.command,
                exc,
            )
        else:
            command.status = "done"
            command.result = result
            executed += 1
        command.finished_at = utcnow()
        session.add(command)
    await session.commit()
    return {"executed": executed, "failed": failed}


async def _execute_command(
    session: AsyncSession,
    settings: Settings,
    command: NodeCommand,
    *,
    redis: Any = None,
) -> str:
    """Run one dispatched command; raise with the actionable reason."""
    if command.command == "policy.sync":
        client = redis
        owned = False
        if client is None:
            client = await CoreContainer.redis_client()
            owned = True
        try:
            summary = await policy.sync_policy(session, client)
        finally:
            if owned:
                await client.aclose()
        entries = ", ".join(f"{name} {count}" for name, count in summary.items())
        return f"Policy maps re-rendered ({entries})" if entries else "Policy maps re-rendered"

    if command.command.startswith("queue."):
        action = command.command.removeprefix("queue.")
        flags = system.QUEUE_ACTIONS.get(action)
        queue_id = str(command.payload.get("queue_id", ""))
        if flags is None or not system.QUEUE_ID_PATTERN.match(queue_id):
            raise ValueError(f"Malformed queue command: {command.command}")
        result = await system.run_command(
            [settings.postsuper_path, *flags, queue_id]
        )
        if result is None:
            raise RuntimeError("postsuper is unavailable on this host")
        if result.code != 0:
            raise RuntimeError(result.output or f"postsuper exited with {result.code}")
        return result.output

    raise ValueError(f"Unknown command: {command.command}")
