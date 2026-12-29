"""Audit-log helper (GLOSSARY: Audit Log).

Adds an entry and flushes it; the caller's transaction commit persists it.

The log is also an input: the sign-in lockout (deny an IP after too
many failed attempts) is driven by the ``auth.*_failed`` entries here,
so restarts cost nothing and the behavior is inspectable like every
other security-relevant action.
"""

import logging
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import get_settings
from mailguardian.models import AuditLog
from mailguardian.services import security_notices
from mailguardian.utils import utcnow

logger = logging.getLogger(__name__)

# The actions that count as one failed sign-in attempt from an IP.
FAILED_SIGN_IN_ACTIONS = (
    "auth.login_failed",
    "auth.mfa_failed",
    "auth.passkey_login_failed",
)


async def log_action(
    session: AsyncSession,
    *,
    action: str,
    actor_id: int | None = None,
    target_type: str | None = None,
    target_id: str | int | None = None,
    detail: dict[str, Any] | None = None,
    ip: str | None = None,
) -> None:
    """Record one security-relevant action in the audit log."""
    session.add(
        AuditLog(
            action=action,
            actor_id=actor_id,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            detail=detail,
            ip=ip,
        )
    )
    await session.flush()


async def count_recent_failures(
    session: AsyncSession, ip: str | None, window: timedelta
) -> int:
    """Failed sign-in attempts from one IP inside the window."""
    if ip is None:
        return 0
    since: datetime = utcnow() - window
    total = (await session.exec(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.action.in_(FAILED_SIGN_IN_ACTIONS))  # type: ignore[attr-defined]
        .where(AuditLog.ip == ip)
        .where(AuditLog.created_at >= since)
    )).one()
    return int(total)


async def assert_sign_in_allowed(session: AsyncSession, ip: str | None) -> None:
    """Deny sign-in from an IP that exhausted its failed-attempt budget.

    The budget is configurable (``MG_AUTH_MAX_FAILED_ATTEMPTS``, 0
    disables the lockout) and the window is the lockout duration, so
    the denial expires on its own after the last real failure.
    """
    settings = get_settings()
    if not settings.auth_max_failed_attempts or ip is None:
        return
    window = timedelta(minutes=settings.auth_lockout_minutes)
    failures = await count_recent_failures(session, ip, window)
    if failures < settings.auth_max_failed_attempts:
        return
    await log_action(
        session,
        action="auth.lockout",
        detail={"ip": ip, "failures": failures},
        ip=ip,
    )
    await session.commit()
    # The lockout is visible beyond the audit log too (#266): one
    # always-on notice to the admin channel per attacking address per
    # hour. A failure here must never mask the denial itself.
    try:
        await security_notices.notify_lockout(session, ip=ip, failures=failures)
    except Exception:  # noqa: BLE001 — the 429 below is what matters
        logger.warning("Lockout notice failed", exc_info=True)
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail={
            "code": "locked_out",
            "message": (
                "Too many failed sign-in attempts; "
                f"try again in {settings.auth_lockout_minutes} minutes"
            ),
        },
    )
