"""Re-injecting stored messages into the mail flow via Postfix sendmail."""

import asyncio
import logging

logger = logging.getLogger(__name__)


async def requeue(
    raw: bytes,
    *,
    sender: str | None,
    recipients: list[str],
    sendmail_path: str,
) -> bool:
    """Hand a stored EML back to Postfix for delivery (release/resend).

    Returns True when sendmail accepted the message.
    """
    if not recipients:
        logger.warning("Requeue refused: no recipients")
        return False
    args = [sendmail_path, "-i"]
    if sender:
        args += ["-f", sender]
    args += ["--", *recipients]
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        logger.error("Requeue failed, could not run %s: %s", sendmail_path, exc)
        return False
    _, stderr = await process.communicate(raw)
    if process.returncode != 0:
        logger.error(
            "Requeue failed (%s): %s", process.returncode, stderr.decode(errors="replace")
        )
        return False
    return True
