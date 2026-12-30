"""Quarantine retention and cleanup (#268).

Held mail the operator has not looked at cannot live forever: storage
fills and privacy says no. Retention is days, resolved per message —
the domain's override first, the instance's global value next, the
safe default last — and it is *live*: both homes are in the database,
so a change applies to the very next cleanup run or list rendering
without a restart.

The ``quarantine.cleanup`` scheduler job deletes expired held
messages — unreleased quarantined ones only; released and delivered
mail is never touched — together with their child records and stored
EML files (one code path with the console's delete, so storage and
database stay consistent), and writes exactly one audit entry per run
summarising what went.
"""

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.audit import log_action
from mailguardian.config import Settings
from mailguardian.models import Domain, DomainPolicy, Message
from mailguardian.services import instance_config
from mailguardian.services.ingestion import delete_stored_message
from mailguardian.utils import utcnow

logger = logging.getLogger(__name__)

# The fallback when no instance configuration exists yet (a fresh
# install before the setup wizard, or tests) — the same value the
# wizard's safe defaults write.
DEFAULT_RETENTION_DAYS = 7

# Retention of 0 means "keep held mail forever" — the operator's
# explicit choice, never the default.
KEEP_FOREVER = 0


async def global_retention_days(session: AsyncSession) -> int:
    """The instance's global retention, from the live configuration."""
    config = await instance_config.get_config(session)
    if config is None:
        return DEFAULT_RETENTION_DAYS
    days = config.values.get("quarantine_retention_days", DEFAULT_RETENTION_DAYS)
    try:
        return max(int(days), 0)
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS


async def set_global_retention_days(session: AsyncSession, days: int) -> int:
    """Write the global retention into the live configuration.

    Applies to the next cleanup run and the next list rendering — no
    restart. Returns the value now in effect.
    """
    config = await instance_config.get_or_create_config(session)
    config.values = {**config.values, "quarantine_retention_days": days}
    session.add(config)
    await session.commit()
    return days


async def retention_by_domain(session: AsyncSession) -> dict[int | None, int]:
    """Effective retention days per domain id, plus None for no-domain.

    A domain's override wins; every other domain inherits the global
    value. Zero means forever.
    """
    global_days = await global_retention_days(session)
    overrides = {
        policy.domain_id: policy.quarantine_retention_days
        for policy in (
            await session.exec(
                select(DomainPolicy).where(
                    DomainPolicy.quarantine_retention_days.is_not(None)  # type: ignore[attr-defined]
                )
            )
        ).all()
    }
    effective: dict[int | None, int] = {None: global_days}
    for domain in (await session.exec(select(Domain))).all():
        override = overrides.get(domain.id)
        effective[domain.id] = (
            global_days if override is None else max(int(override), 0)
        )
    return effective


async def expires_at_for(
    session: AsyncSession, messages: list[Message]
) -> dict[int, datetime | None]:
    """When each message leaves quarantine — None for anything not held.

    Only unreleased quarantined messages expire; released and delivered
    mail keeps its records (and its stored copy) for as long as the
    message store does.
    """
    retention = await retention_by_domain(session)
    result: dict[int, datetime | None] = {}
    for message in messages:
        held = message.verdict == "quarantine" and message.released_at is None
        if not held or message.id is None:
            result[message.id] = None
            continue
        days = retention.get(message.domain_id, retention[None])
        result[message.id] = held_expires_at(message, days)
    return result


def held_expires_at(message: Message, days: int) -> datetime | None:
    """When a held message leaves quarantine — None when kept forever."""
    if days <= KEEP_FOREVER:
        return None
    from mailguardian.utils import as_aware

    created = as_aware(message.created_at) if message.created_at else utcnow()
    return created + timedelta(days=days)


async def cleanup_expired(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    """Delete expired held messages; return the run's summary.

    Unreleased quarantined messages past their domain's retention go —
    with every child record and the stored EML — released and
    delivered messages are never touched, and 0-day retention keeps
    everything. One audit entry summarises the run, whether or not
    anything expired.
    """
    now = utcnow()
    retention = await retention_by_domain(session)

    deleted = 0
    bytes_freed = 0
    by_domain: dict[str, int] = {}
    domain_names = {
        domain.id: domain.name
        for domain in (await session.exec(select(Domain))).all()
    }
    for domain_id, days in retention.items():
        if days <= KEEP_FOREVER:
            continue
        cutoff = now - timedelta(days=days)
        query = (
            select(Message)
            .where(Message.verdict == "quarantine")
            .where(Message.released_at.is_(None))  # type: ignore[attr-defined]
            .where(Message.created_at < cutoff)
        )
        if domain_id is None:
            query = query.where(Message.domain_id.is_(None))  # type: ignore[attr-defined]
        else:
            query = query.where(Message.domain_id == domain_id)
        for message in (await session.exec(query)).all():
            await delete_stored_message(session, settings, message)
            deleted += 1
            bytes_freed += message.size or 0
            name = domain_names.get(domain_id or 0, "(no domain)")
            by_domain[name] = by_domain.get(name, 0) + 1
    summary = {"deleted": deleted, "bytes_freed": bytes_freed, "by_domain": by_domain}
    await log_action(session, action="quarantine.cleanup", detail=summary)
    await session.commit()
    if deleted:
        logger.info("Quarantine cleanup deleted %d held messages", deleted)
    return summary
