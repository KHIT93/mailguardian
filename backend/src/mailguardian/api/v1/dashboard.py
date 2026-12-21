"""Dashboard endpoints: system health, the Postfix queue, actions on it
(GLOSSARY: Dashboard).

Rspamd and Redis are probed through their clients; Postfix and friends
through the host command seam in ``services/system`` — every command
runs exec'd (no shell), and tests stub the seam.
"""

import json
import os
import re
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status

from mailguardian import __version__
from mailguardian.api.deps import (
    AdminUserDep,
    RedisClientDep,
    RspamdControllerDep,
    SessionDep,
)
from mailguardian.audit import log_action
from mailguardian.config import get_settings
from mailguardian.schemas.dashboard import (
    QueueActionResult,
    QueueEntry,
    QueuePage,
    QueueRecipient,
    ServiceStatus,
    SystemStatus,
)
from mailguardian.services import system
from mailguardian.services.rspamd import RspamdError

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

# postsuper management actions, by the Dashboard's name for them.
QUEUE_ACTIONS: dict[str, list[str]] = {
    "delete": ["-d"],
    "hold": ["-h"],
    "release": ["-H"],
    "requeue": ["-r"],
}

# Postfix queue ids are alphanumeric (an optional ! marks a hold);
# anything else never reaches postsuper.
QUEUE_ID_PATTERN = re.compile(r"^[A-Za-z0-9!]+$")


async def _rspamd_status(rspamd) -> ServiceStatus:  # noqa: ANN001
    try:
        up = await rspamd.ping()
        version = (await rspamd.stat()).version if up else None
        return ServiceStatus(name="rspamd", up=up, version=version)
    except RspamdError as exc:
        return ServiceStatus(name="rspamd", up=False, detail=str(exc))


async def _redis_status(redis) -> ServiceStatus:  # noqa: ANN001
    try:
        await redis.ping()
        info = await redis.info("server")
        return ServiceStatus(
            name="redis", up=True, version=str(info.get("redis_version"))
        )
    except Exception as exc:  # noqa: BLE001 — any Redis failure means down
        return ServiceStatus(name="redis", up=False, detail=str(exc))


async def _postfix_status() -> ServiceStatus:
    settings = get_settings()
    active = await system.systemd_service_active(
        settings.systemctl_path, "postfix"
    )
    if active is None:
        return ServiceStatus(
            name="postfix", up=None, detail="systemd probe unavailable"
        )
    version = await system.command_version(
        [settings.postconf_path, "-h", "mail_version"]
    )
    return ServiceStatus(name="postfix", up=active, version=version)


async def _clamav_status() -> ServiceStatus:
    settings = get_settings()
    version = await system.command_version([settings.clamscan_path, "--version"])
    if version is None:
        return ServiceStatus(name="clamav", up=None, detail="clamscan unavailable")
    return ServiceStatus(name="clamav", up=True, version=version)


@router.get("/system")
async def system_status(
    _admin: AdminUserDep,
    rspamd: RspamdControllerDep,
    redis: RedisClientDep,
    _session: SessionDep,
) -> SystemStatus:
    """Service status, versions and load — the admin's at-a-glance view."""
    services = [
        ServiceStatus(name="backend", up=True, version=__version__),
        await _rspamd_status(rspamd),
        await _postfix_status(),
        await _redis_status(redis),
        await _clamav_status(),
    ]
    load_1, load_5, load_15 = os.getloadavg()
    return SystemStatus(
        services=services,
        load={"1": load_1, "5": load_5, "15": load_15},
    )


def _parse_queue(raw: str) -> list[QueueEntry]:
    """Parse ``postqueue -j`` output into queue entries."""
    entries: list[QueueEntry] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        arrival = item.get("arrival_time")
        entries.append(
            QueueEntry(
                queue_id=str(item.get("queue_id", "")),
                queue_name=str(item.get("queue_name", "")),
                arrival_time=datetime.fromtimestamp(float(arrival or 0), tz=UTC),
                message_size=int(item.get("message_size", 0)),
                sender=str(item.get("sender", "")),
                recipients=[
                    QueueRecipient(
                        address=str(recipient.get("address", "")),
                        delay_reason=recipient.get("delay_reason"),
                    )
                    for recipient in item.get("recipients", [])
                ],
            )
        )
    return entries


@router.get("/queue")
async def mail_queue(_admin: AdminUserDep) -> QueuePage:
    """The Postfix mail queue, as postqueue reports it."""
    settings = get_settings()
    result = await system.run_command([settings.postqueue_path, "-j"])
    if result is None:
        return QueuePage(items=[], available=False)
    return QueuePage(items=_parse_queue(result.output), available=True)


@router.post("/queue/{queue_id}/{action}", status_code=status.HTTP_200_OK)
async def manage_queue_entry(
    queue_id: str,
    action: str,
    admin: AdminUserDep,
    session: SessionDep,
) -> QueueActionResult:
    """Act on one queued message: delete, hold, release or requeue."""
    flags = QUEUE_ACTIONS.get(action)
    if flags is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown queue action: {action}",
        )
    if not QUEUE_ID_PATTERN.match(queue_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Malformed queue id",
        )
    settings = get_settings()
    result = await system.run_command(
        [settings.postsuper_path, *flags, queue_id]
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="postsuper is unavailable on this host",
        )
    if result.code != 0:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=result.output or f"postsuper exited with {result.code}",
        )
    await log_action(
        session,
        action=f"queue.{action}",
        actor_id=admin.id,
        target_type="postfix_queue",
        target_id=queue_id,
    )
    await session.commit()
    return QueueActionResult(queue_id=queue_id, action=action, output=result.output)
