"""System-level probes for the Dashboard (GLOSSARY: Dashboard).

Everything that needs the host — Postfix, systemd, ClamAV — runs
through :func:`run_command`, so tests can stub the OS away. Rspamd and
Redis are probed through their own clients elsewhere; this module owns
the operating-system side only — including the Postfix queue parsing
and postsuper action flags the Dashboard (#232) and the fleet layer
(#240) share.
"""

import asyncio
import json
import logging
import re
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

# postsuper management actions, by the Dashboard's name for them
# (#232 locally, #240 dispatched to nodes).
QUEUE_ACTIONS: dict[str, list[str]] = {
    "delete": ["-d"],
    "hold": ["-h"],
    "release": ["-H"],
    "requeue": ["-r"],
}

# Postfix queue ids are alphanumeric (an optional ! marks a hold);
# anything else never reaches postsuper.
QUEUE_ID_PATTERN = re.compile(r"^[A-Za-z0-9!]+$")


@dataclass
class CommandResult:
    """One finished system command."""

    code: int
    output: str


async def run_command(args: list[str], *, timeout: float = 5.0) -> CommandResult | None:
    """Run a system command; ``None`` when it cannot run at all.

    The command list is exec'd directly (never a shell), arguments are
    never interpolated into a string.
    """
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except (FileNotFoundError, PermissionError):
        return None
    try:
        stdout, _stderr = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError:
        process.kill()
        await process.wait()
        return None
    return CommandResult(
        code=process.returncode or 0, output=stdout.decode(errors="replace").strip()
    )


async def systemd_service_active(systemctl_path: str, name: str) -> bool | None:
    """Whether systemd reports the service active; None when unknown."""
    result = await run_command([systemctl_path, "is-active", name])
    if result is None:
        return None
    return result.code == 0 and result.output == "active"


async def command_version(args: list[str]) -> str | None:
    """The first line of a ``--version``-style command, or None."""
    result = await run_command(args)
    if result is None or result.code != 0 or not result.output:
        return None
    return result.output.splitlines()[0]


def parse_queue(raw: str) -> list[dict]:
    """Parse ``postqueue -j`` output lines into plain queue dicts.

    The dashboard wraps these in its response schema (#232); the fleet
    heartbeat stores them in the node's report (#240). Each entry
    carries the arrival both as an epoch (age math) and as an ISO stamp
    (storage and API). Lines that do not parse are skipped, exactly
    like the dashboard always did.
    """
    entries: list[dict] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        epoch = float(item.get("arrival_time") or 0)
        entries.append(
            {
                "queue_id": str(item.get("queue_id", "")),
                "queue_name": str(item.get("queue_name", "")),
                "arrival_epoch": epoch,
                "arrival_time": datetime.fromtimestamp(epoch, tz=UTC).isoformat(),
                "message_size": int(item.get("message_size", 0)),
                "sender": str(item.get("sender", "")),
                "recipients": [
                    {
                        "address": str(recipient.get("address", "")),
                        "delay_reason": recipient.get("delay_reason"),
                    }
                    for recipient in item.get("recipients", [])
                ],
            }
        )
    return entries


def oldest_queue_arrival(entries: list[dict]) -> datetime | None:
    """The oldest arrival in parsed queue entries, if any parse."""
    stamps = [
        datetime.fromtimestamp(entry["arrival_epoch"], tz=UTC)
        for entry in entries
        if entry.get("arrival_epoch")
    ]
    return min(stamps) if stamps else None


def disk_percent(store_dir: str | Path) -> float:
    """Percent used on the filesystem that holds the message store.

    The store is created lazily — the first stored message makes the
    directory — so the probe makes it itself: asking about a directory
    that does not exist yet (a fresh install, a fresh checkout) must
    answer, not crash the whole report or checks batch around it.
    """
    store = Path(store_dir)
    store.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(store)
    return usage.used * 100 / usage.total
