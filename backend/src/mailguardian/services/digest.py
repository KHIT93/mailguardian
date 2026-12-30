"""The quarantine digest (#269): held mail, per user, on their terms.

The most user-visible notification, and the only opt-in one: nothing
sends until the operator enables the class
(``MG_NOTIFY_DIGEST_ENABLED``) and a user's effective frequency is
daily or weekly.

**Recipients map to mailboxes, exactly** (#269's early decision): a
held message belongs to the digest of the user whose address is among
its recipients. Aliases, shared mailboxes and distribution lists are
not expanded — mail held for an address with no account has no digest
recipient; those addresses need an account (or an alias feature, if
demand ever asks for one) to see their held mail in a digest.

**Frequency resolves per user** — the user's own choice first, the
domain's override next, the instance's global default last — and all
three homes are in the database, so a change applies to the very next
run without a restart. **No empty digests**: the window is everything
held since the user's last sent digest (or one period, for the first
one); a window with nothing new sends nothing.

The "Held because" line reuses the signals' own prose (#239) — the
same explanation the console shows — and each item carries how long it
has left under retention (#268). Metadata level follows the user's
preference: full detail, sender only, or counts only; the list is
capped and the overflow collapses into a count. Links point into the
authenticated console, never tokenized (#261's safety rules).
"""

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import (
    DomainPolicy,
    Message,
    MessageSignal,
    NotificationAttempt,
    User,
    UserDomain,
)
from mailguardian.services import instance_config, outbox, retention
from mailguardian.services.notification_templates import (
    DigestItem,
    QuarantineDigestContext,
)
from mailguardian.utils import as_aware, utcnow

logger = logging.getLogger(__name__)

FREQUENCIES = ("daily", "weekly", "off")
METADATA_LEVELS = ("full", "sender", "counts")

PERIODS = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}

# The list cap (#261): at most this many items in detail, the rest as
# a count with the console link carrying them.
DIGEST_CAP = 20


async def global_frequency(session: AsyncSession) -> str:
    """The instance's default digest frequency (from the live config)."""
    config = await instance_config.get_config(session)
    if config is None:
        return "daily"
    value = config.values.get("digest_frequency", "daily")
    return value if value in FREQUENCIES else "daily"


async def set_global_frequency(session: AsyncSession, frequency: str) -> str:
    """Write the default frequency into the live configuration."""
    if frequency not in FREQUENCIES:
        raise ValueError(f"frequency must be one of {FREQUENCIES}")
    config = await instance_config.get_or_create_config(session)
    config.values = {**config.values, "digest_frequency": frequency}
    session.add(config)
    await session.commit()
    return frequency


async def effective_frequency(
    session: AsyncSession, user: User, memberships: list[Any] | None = None
) -> str:
    """daily | weekly | off: the user's choice, else the domain's
    override, else the instance default."""
    if user.digest_frequency in FREQUENCIES:
        return str(user.digest_frequency)
    if memberships is None:
        memberships = (
            await session.exec(select(UserDomain).where(UserDomain.user_id == user.id))
        ).all()
    domain_ids = {m.domain_id for m in memberships}
    if domain_ids:
        overrides = [
            policy.digest_frequency
            for policy in (
                await session.exec(
                    select(DomainPolicy).where(
                        DomainPolicy.domain_id.in_(domain_ids),  # type: ignore[attr-defined]
                        DomainPolicy.digest_frequency.is_not(None),  # type: ignore[attr-defined]
                    )
                )
            ).all()
        ]
        if overrides:
            # A user of several domains with conflicting overrides gets
            # the most communicative one — held mail should be visible.
            for preferred in ("daily", "weekly", "off"):
                if preferred in overrides:
                    return preferred
    return await global_frequency(session)


async def _last_digest_at(session: AsyncSession, recipient: str) -> datetime | None:
    """When the user's last digest was queued — the window starts here."""
    row = (
        await session.exec(
            select(NotificationAttempt)
            .where(NotificationAttempt.notification_class == "quarantine.digest")
            .where(NotificationAttempt.recipient == recipient)
            .where(NotificationAttempt.dedupe_key != "digest:test")  # type: ignore[attr-defined]
            .order_by(NotificationAttempt.created_at.desc())  # type: ignore[attr-defined]
        )
    ).first()
    if row is None:
        return None
    return as_aware(row.created_at)


async def held_messages_for(
    session: AsyncSession,
    user: User,
    *,
    since: datetime,
) -> list[Message]:
    """Held, unreleased messages addressed to this user since ``since``.

    The digest shows a user only their own held mail (#269): the
    address must be among the message's recipients, exactly.
    """
    rows = (
        await session.exec(
            select(Message)
            .where(Message.verdict == "quarantine")
            .where(Message.released_at.is_(None))  # type: ignore[attr-defined]
            .where(Message.created_at >= since)
            .order_by(Message.created_at)
        )
    ).all()
    return [message for message in rows if user.email in message.recipients]


async def _held_because(session: AsyncSession, message: Message) -> str | None:
    """The fired signals' prose — the console's own explanation."""
    signals = (
        await session.exec(
            select(MessageSignal)
            .where(MessageSignal.message_id == message.id)
            .where(MessageSignal.fired.is_(True))  # type: ignore[attr-defined]
            .order_by(MessageSignal.name)
        )
    ).all()
    explanations = [s.explanation for s in signals if s.explanation]
    return " ".join(explanations) or None


async def build_digest(
    session: AsyncSession,
    *,
    user: User,
    frequency: str,
    window: timedelta,
    since: datetime | None = None,
) -> tuple[QuarantineDigestContext, int]:
    """Render one user's digest context and how many items it covers.

    ``frequency`` is the label the digest carries (the user's effective
    one); ``since`` opens the window (the last digest, or one period
    back for the first); the test path may widen the window
    deliberately without relabeling.
    """
    now = utcnow()
    start = as_aware(since) if since is not None else now - window
    messages = await held_messages_for(session, user, since=start)

    metadata_level = user.digest_metadata_level or "full"
    if metadata_level not in METADATA_LEVELS:
        metadata_level = "full"
    expiries = await retention.expires_at_for(session, messages)

    items: list[DigestItem] = []
    for message in messages[:DIGEST_CAP]:
        expires_at = expiries.get(message.id)
        days_left = (
            (as_aware(expires_at) - now).days + 1
            if expires_at is not None
            else None
        )
        items.append(
            DigestItem(
                sender=message.sender or "(unknown sender)",
                subject=message.subject,
                held_at=as_aware(message.created_at),
                held_because=await _held_because(session, message),
                message_uuid=str(message.uuid),
                expires_in_days=days_left,
            )
        )
    collapsed = max(len(messages) - DIGEST_CAP, 0)
    context = QuarantineDigestContext(
        frequency=frequency,  # type: ignore[arg-type]  (resolved by the caller)
        items=items,
        collapsed_likely_spam=collapsed,
        metadata_level=metadata_level,  # type: ignore[arg-type]
        when=now,
    )
    return context, len(messages)


def _period_key(frequency: str, at: datetime) -> str:
    """The dedupe thread for one user's digest in one period."""
    if frequency == "weekly":
        return f"{at.isocalendar().year}-W{at.isocalendar().week:02d}"
    return at.strftime("%Y-%m-%d")


async def _enqueue_digest(
    session: AsyncSession,
    settings: Settings,
    *,
    user: User,
    context: QuarantineDigestContext,
    dedupe_key: str,
) -> list[NotificationAttempt]:
    return await outbox.enqueue(
        session,
        settings,
        notification_class="quarantine.digest",
        context=context,
        recipients=[user.email],
        dedupe_key=dedupe_key,
    )


async def run_digests(session: AsyncSession, settings: Settings) -> dict[str, int]:
    """Send every due digest — the scheduler job's body.

    Due means: the class is enabled, the user's effective frequency is
    daily or weekly, and either they have never had a digest or the
    last one is older than their period. Nothing new held → nothing
    sent (no empty digests).
    """
    if not settings.notify_digest_enabled:
        return {"due": 0, "sent": 0}

    users = (await session.exec(select(User).where(User.is_active == True))).all()  # noqa: E712
    due = 0
    sent = 0
    for user in users:
        frequency = await effective_frequency(session, user)
        if frequency == "off":
            continue
        period = PERIODS[frequency]
        last = await _last_digest_at(session, user.email)
        now = utcnow()
        if last is not None and as_aware(last) > now - period:
            continue  # not due yet
        due += 1
        context, held = await build_digest(
            session, user=user, frequency=frequency, window=period, since=last
        )
        if held == 0:
            continue  # no empty digests
        await _enqueue_digest(
            session,
            settings,
            user=user,
            context=context,
            dedupe_key=f"digest:{user.uuid}:{_period_key(frequency, now)}",
        )
        sent += 1
    return {"due": due, "sent": sent}


async def send_test_digest(
    session: AsyncSession,
    settings: Settings,
    *,
    user: User,
) -> tuple[list[NotificationAttempt], int]:
    """The 'Send test' button: this user's digest, right now.

    Same shape as the real one — their metadata level, their held
    mail, the retention countdown — over the wider of their period or
    the last week, so there is usually something to look at. The
    ``digest:test`` thread supersedes repeated tests; it never counts
    as the user's last digest, so a real one still comes when due.
    """
    frequency = await effective_frequency(session, user)
    window = max(PERIODS.get(frequency, timedelta(days=1)), timedelta(days=7))
    context, held = await build_digest(
        session,
        user=user,
        frequency=frequency if frequency != "off" else "daily",
        window=window,
        since=utcnow() - window,
    )
    attempts = await _enqueue_digest(
        session,
        settings,
        user=user,
        context=context,
        dedupe_key="digest:test",
    )
    return attempts, held
