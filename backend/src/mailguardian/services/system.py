"""System-level probes for the Dashboard (GLOSSARY: Dashboard).

Everything that needs the host — Postfix, systemd, ClamAV — runs
through :func:`run_command`, so tests can stub the OS away. Rspamd and
Redis are probed through their own clients elsewhere; this module owns
the operating-system side only.
"""

import asyncio
import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)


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
