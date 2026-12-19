"""Audit-log helper (GLOSSARY: Audit Log).

Adds an entry and flushes it; the caller's transaction commit persists it.
"""

from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import AuditLog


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
