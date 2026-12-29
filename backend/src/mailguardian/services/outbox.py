"""The notification outbox and delivery log (#264).

Producers (#265–#269) never send: they call :func:`enqueue`, which
applies the catalogue's opt-in policy (#261), renders the content once
through the templates (#263) and writes one pending row per recipient.
The ``notifications.drain`` scheduler job sends those rows through the
transport layer (#262) with retries, backoff and a per-run rate limit
— asynchronous and best-effort by construction, never in the milter or
an API request path.

Two rules keep a broken world from becoming a flood of mail:

- **Dedupe.** Rows in one event thread share a ``dedupe_key`` (an
  alert's start, reminders and recovery; a digest period). A newer
  pending row supersedes an older one with the same key, and the drain
  sends only the newest row per key — so after a transport outage the
  recipient gets the current state, not the backlog, and a flapping
  service cannot queue a stream of alerts. Rows already sent are never
  superseded: state changes that were delivered stay delivered.
- **Policy at send time too.** A monitoring class switched off while
  rows sit queued stops exactly those rows; security notices are
  always-on (#261) and drain regardless.
"""

import logging
from datetime import timedelta
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import NotificationAttempt
from mailguardian.models.notification import (
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_SENT,
    STATUS_SUPERSEDED,
)
from mailguardian.services import outbound
from mailguardian.services.notification_defs import (
    CATALOGUE_BY_KEY,
    class_enabled,
)
from mailguardian.services.notification_templates import render_notification
from mailguardian.utils import utcnow

logger = logging.getLogger(__name__)


async def enqueue(
    session: AsyncSession,
    settings: Settings,
    *,
    notification_class: str,
    context: Any,
    recipients: list[str],
    dedupe_key: str | None = None,
) -> list[NotificationAttempt]:
    """Queue one notification per recipient, if policy allows it.

    Returns the rows created — empty when the class is switched off
    (#261: switching off a monitoring alert stops only that alert) or
    when no recipient is configured (a fresh install stays silent).
    A pending row with the same dedupe key is superseded: the newest
    state of an event thread is the one that will be sent.
    """
    notification_class_def = CATALOGUE_BY_KEY.get(notification_class)
    if notification_class_def is None:
        raise KeyError(f"Unknown notification class: {notification_class}")
    if not class_enabled(notification_class_def, settings):
        return []
    if not recipients:
        return []

    # Render once, at enqueue time: the row stores exactly what was
    # meant, under the template version that produced it.
    rendered = render_notification(notification_class, context, settings)

    now = utcnow()
    created: list[NotificationAttempt] = []
    for recipient in recipients:
        if dedupe_key is not None:
            stale = (
                await session.exec(
                    select(NotificationAttempt)
                    .where(NotificationAttempt.notification_class == notification_class)
                    .where(NotificationAttempt.recipient == recipient)
                    .where(NotificationAttempt.dedupe_key == dedupe_key)
                    .where(NotificationAttempt.status == STATUS_PENDING)
                )
            ).all()
            for row in stale:
                row.status = STATUS_SUPERSEDED
                session.add(row)
        created.append(
            NotificationAttempt(
                notification_class=notification_class,
                template_version=rendered.template_version,
                recipient=recipient,
                subject=rendered.subject,
                text=rendered.text,
                html=rendered.html,
                dedupe_key=dedupe_key,
                created_at=now,
            )
        )
        session.add(created[-1])
    await session.commit()
    for row in created:
        await session.refresh(row)
    return created


def _message_for(row: NotificationAttempt) -> outbound.OutboundMessage:
    """Rebuild the sendable message from a row's stored content."""
    return outbound.OutboundMessage(
        subject=row.subject,
        text=row.text,
        html=row.html,
        recipients=[row.recipient],
    )


def _supersede(row: NotificationAttempt) -> None:
    row.status = STATUS_SUPERSEDED
    row.next_attempt_at = None


async def drain(session: AsyncSession, settings: Settings) -> dict[str, int]:
    """Send due pending notifications through the transport layer.

    Rate-limited to ``notify_outbox_batch`` sends per run. Failures
    retry with linear backoff up to ``notify_retry_attempts`` times,
    then the row fails terminally with the last error — visible in the
    delivery log. Never raises: one broken transport must not stop the
    scheduler run.
    """
    now = utcnow()
    due = (
        await session.exec(
            select(NotificationAttempt)
            .where(NotificationAttempt.status == STATUS_PENDING)
            .where(
                (NotificationAttempt.next_attempt_at.is_(None))  # type: ignore[arg-type]
                | (NotificationAttempt.next_attempt_at <= now)
            )
            .order_by(NotificationAttempt.created_at, NotificationAttempt.id)
            .limit(settings.notify_outbox_batch)
        )
    ).all()

    summary = {"sent": 0, "retrying": 0, "failed": 0, "superseded": 0}

    # The newest row per dedupe key wins — older pending rows for the
    # same thread never send. Rows without a key always send.
    newest_per_key: dict[tuple[str, str, str | None], NotificationAttempt] = {}
    for row in due:
        key = (row.notification_class, row.recipient, row.dedupe_key)
        if row.dedupe_key is None:
            continue
        current = newest_per_key.get(key)
        if current is None or (row.id or 0) > (current.id or 0):
            newest_per_key[key] = row

    for row in due:
        # A class switched off after enqueue stops its queued rows;
        # security notices are always-on and keep draining (#261).
        class_def = CATALOGUE_BY_KEY.get(row.notification_class)
        if class_def is not None and not class_enabled(class_def, settings):
            _supersede(row)
            summary["superseded"] += 1
            session.add(row)
            continue
        key = (row.notification_class, row.recipient, row.dedupe_key)
        if row.dedupe_key is not None and newest_per_key.get(key) is not row:
            _supersede(row)
            summary["superseded"] += 1
            session.add(row)
            continue

        row.attempts += 1
        try:
            await outbound.send_notification(settings, _message_for(row))
        except outbound.OutboundError as exc:
            row.last_error = str(exc)
            if row.attempts >= settings.notify_retry_attempts:
                row.status = STATUS_FAILED
                row.next_attempt_at = None
                summary["failed"] += 1
                logger.warning(
                    "Notification %s to %s failed permanently: %s",
                    row.notification_class,
                    row.recipient,
                    exc,
                )
            else:
                row.next_attempt_at = utcnow() + timedelta(
                    seconds=row.attempts * settings.notify_retry_backoff_seconds
                )
                summary["retrying"] += 1
                logger.info(
                    "Notification %s to %s failed (%s), retrying",
                    row.notification_class,
                    row.recipient,
                    exc,
                )
        else:
            row.status = STATUS_SENT
            row.sent_at = utcnow()
            row.last_error = None
            row.next_attempt_at = None
            summary["sent"] += 1
        session.add(row)

    await session.commit()
    return summary
