"""Outbox and delivery log tests (#264).

Enqueue applies the catalogue policy and renders once; the drain sends
with retries, backoff and a rate limit; dedupe means an outage recovers
with one current notice instead of the backlog, and switching off a
monitoring alert stops only its queued rows — security notices are
always-on and keep moving. The transport is always a fake.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import NotificationAttempt
from mailguardian.services import outbox
from mailguardian.services.notification_templates import (
    AccountChangeContext,
    SignInAlertContext,
    SystemAlertContext,
)
from mailguardian.services.outbound import OutboundError
from mailguardian.utils import utcnow

# run_db runs an async (session) -> result function and commits.
RunDb = Callable[[Callable[[AsyncSession], Awaitable[Any]]], Any]

WHEN = datetime(2026, 12, 29, 14, 3, tzinfo=UTC)


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "notify_from": "MailGuardian <mailguardian@example.org>",
        "notify_retry_attempts": 5,
        "notify_retry_backoff_seconds": 300,
        "notify_outbox_batch": 50,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def account_change() -> AccountChangeContext:
    return AccountChangeContext(
        summary="Your password was changed", when=WHEN, ip="203.0.113.7"
    )


def signin_alert() -> SignInAlertContext:
    return SignInAlertContext(
        account_email="alice@example.org",
        summary="A sign-in from a new device",
        when=WHEN,
        ip="203.0.113.7",
    )


def system_alert(state: str = "started") -> SystemAlertContext:
    return SystemAlertContext(
        title="Postfix is not running",
        impact="Incoming mail is stopped.",
        state=state,  # type: ignore[arg-type]
        when=WHEN,
    )


async def enqueue_security_notice(session: AsyncSession) -> list[NotificationAttempt]:
    return await outbox.enqueue(
        session,
        make_settings(),
        notification_class="security.account_change",
        context=account_change(),
        recipients=["alice@example.org"],
    )


async def first_row(session: AsyncSession) -> NotificationAttempt | None:
    return (
        await session.exec(select(NotificationAttempt).order_by(NotificationAttempt.id))
    ).first()


def test_enqueue_creates_one_rendered_row_per_recipient(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> list[NotificationAttempt]:
        return await outbox.enqueue(
            session,
            make_settings(),
            notification_class="security.signin_alert",
            context=signin_alert(),
            recipients=["alice@example.org", "admin@example.org"],
            dedupe_key="signin:alice:203.0.113.7",
        )

    rows = run_db(_seed)
    assert len(rows) == 2
    assert {row.recipient for row in rows} == {"alice@example.org", "admin@example.org"}
    for row in rows:
        assert row.status == "pending"
        assert row.attempts == 0
        assert row.subject == "MailGuardian: A sign-in from a new device"
        assert row.text and row.html
        assert row.template_version >= 1
        assert row.dedupe_key == "signin:alice:203.0.113.7"


def test_enqueue_respects_the_opt_in_policy(run_db: RunDb) -> None:
    """Switching off a monitoring alert stops only that alert."""

    async def _seed(session: AsyncSession) -> list[NotificationAttempt]:
        settings = make_settings(notify_system_alerts_enabled=False)
        stopped = await outbox.enqueue(
            session,
            settings,
            notification_class="system.alert",
            context=system_alert(),
            recipients=["admin@example.org"],
        )
        security = await enqueue_security_notice(session)
        return stopped + security

    rows = run_db(_seed)
    # The disabled monitoring class queues nothing; the always-on
    # security notice still does.
    assert [row.notification_class for row in rows] == ["security.account_change"]


def test_enqueue_without_recipients_is_silent(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> list[NotificationAttempt]:
        return await outbox.enqueue(
            session,
            make_settings(),
            notification_class="security.account_change",
            context=account_change(),
            recipients=[],
        )

    assert run_db(_seed) == []


def test_enqueue_rejects_unknown_classes(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> list[NotificationAttempt]:
        return await outbox.enqueue(
            session,
            make_settings(),
            notification_class="no-such-class",
            context=signin_alert(),
            recipients=["alice@example.org"],
        )

    with pytest.raises(KeyError, match="no-such-class"):
        run_db(_seed)


def test_enqueue_supersedes_only_pending_rows_in_a_thread(run_db: RunDb) -> None:
    """A newer state replaces an unsent one; delivered states stay."""

    async def _seed(session: AsyncSession) -> None:
        settings = make_settings()
        await outbox.enqueue(
            session,
            settings,
            notification_class="system.alert",
            context=system_alert("started"),
            recipients=["admin@example.org"],
            dedupe_key="alert:postfix",
        )
        await outbox.enqueue(
            session,
            settings,
            notification_class="system.alert",
            context=system_alert("reminder"),
            recipients=["admin@example.org"],
            dedupe_key="alert:postfix",
        )

    run_db(_seed)

    async def _inspect(session: AsyncSession) -> dict[str, NotificationAttempt]:
        rows = (await session.exec(select(NotificationAttempt))).all()
        return {row.subject: row for row in rows}

    by_subject = run_db(_inspect)
    assert by_subject["MailGuardian: Postfix is not running"].status == "superseded"
    assert (
        by_subject["MailGuardian: Still at risk — Postfix is not running"].status
        == "pending"
    )


def test_drain_sends_due_rows_and_marks_them(
    run_db: RunDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[Any] = []

    async def fake_send(_settings: Any, message: Any) -> str:
        sent.append(message)
        return "local"

    monkeypatch.setattr(outbox.outbound, "send_notification", fake_send)
    run_db(enqueue_security_notice)

    summary = run_db(lambda session: outbox.drain(session, make_settings()))
    assert summary == {"sent": 1, "retrying": 0, "failed": 0, "superseded": 0}
    assert len(sent) == 1
    assert sent[0].recipients == ["alice@example.org"]
    assert sent[0].subject == "MailGuardian: Your password was changed"

    row = run_db(first_row)
    assert row is not None
    assert row.status == "sent"
    assert row.attempts == 1
    assert row.sent_at is not None
    assert row.last_error is None


def test_drain_retries_with_backoff_then_fails_terminally(
    run_db: RunDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_send(*_args: Any) -> str:
        raise OutboundError("sendmail exited with 1: relaying denied")

    monkeypatch.setattr(outbox.outbound, "send_notification", failing_send)
    run_db(enqueue_security_notice)

    # Backoff of zero keeps the row due immediately; two allowed
    # attempts mean the second failure is terminal.
    settings = make_settings(notify_retry_attempts=2, notify_retry_backoff_seconds=0)
    drain = lambda session: outbox.drain(session, settings)  # noqa: E731

    first = run_db(drain)
    assert first == {"sent": 0, "retrying": 1, "failed": 0, "superseded": 0}
    row = run_db(first_row)
    assert row is not None
    assert row.status == "pending"
    assert row.attempts == 1
    assert "relaying denied" in (row.last_error or "")

    second = run_db(drain)
    assert second == {"sent": 0, "retrying": 0, "failed": 1, "superseded": 0}
    failed = run_db(first_row)
    assert failed is not None
    assert failed.status == "failed"
    assert failed.attempts == 2
    assert "relaying denied" in (failed.last_error or "")


def test_drain_respects_backoff_windows(
    run_db: RunDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_send(*_args: Any) -> str:
        raise OutboundError("SMTP delivery failed: connection refused")

    monkeypatch.setattr(outbox.outbound, "send_notification", failing_send)
    run_db(enqueue_security_notice)
    settings = make_settings(notify_retry_backoff_seconds=300)
    drain = lambda session: outbox.drain(session, settings)  # noqa: E731

    run_db(drain)
    row = run_db(first_row)
    assert row is not None
    assert row.next_attempt_at is not None
    # A drain inside the backoff window leaves the row alone.
    summary = run_db(drain)
    assert summary == {"sent": 0, "retrying": 0, "failed": 0, "superseded": 0}
    assert run_db(first_row).attempts == 1


def test_drain_collapses_a_backlog_to_the_newest_row(
    run_db: RunDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Outage recovery: one current notice, not the queued backlog."""
    sent: list[str] = []

    async def fake_send(_settings: Any, message: Any) -> str:
        sent.append(message.subject)
        return "local"

    monkeypatch.setattr(outbox.outbound, "send_notification", fake_send)

    async def _seed(session: AsyncSession) -> None:
        # Three notices queued while the transport was down — the
        # shape a long outage leaves behind.
        for subject in (
            "MailGuardian: Postfix is not running",
            "MailGuardian: Still at risk — Postfix is not running",
            "MailGuardian: Still at risk — Postfix is not running",
        ):
            session.add(
                NotificationAttempt(
                    notification_class="system.alert",
                    recipient="admin@example.org",
                    subject=subject,
                    text="body",
                    dedupe_key="alert:postfix",
                    created_at=utcnow(),
                )
            )

    run_db(_seed)
    summary = run_db(lambda session: outbox.drain(session, make_settings()))
    assert summary["sent"] == 1
    assert summary["superseded"] == 2
    assert len(sent) == 1  # no flood, no duplicates


def test_drain_rate_limits_sends_per_run(
    run_db: RunDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_send(*_args: Any) -> str:
        return "local"

    monkeypatch.setattr(outbox.outbound, "send_notification", fake_send)

    async def _seed(session: AsyncSession) -> None:
        for index in range(4):
            session.add(
                NotificationAttempt(
                    notification_class="security.signin_alert",
                    recipient=f"user{index}@example.org",
                    subject=f"MailGuardian: alert {index}",
                    text="body",
                    dedupe_key=f"signin:user{index}",
                    created_at=utcnow(),
                )
            )

    run_db(_seed)
    settings = make_settings(notify_outbox_batch=2)
    drain = lambda session: outbox.drain(session, settings)  # noqa: E731

    assert run_db(drain)["sent"] == 2
    assert run_db(drain)["sent"] == 2


def test_drain_stops_queued_rows_of_a_switched_off_class(
    run_db: RunDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A toggle flipped while mail sits queued stops exactly that mail."""
    sent: list[str] = []

    async def fake_send(_settings: Any, message: Any) -> str:
        sent.append(message.subject)
        return "local"

    monkeypatch.setattr(outbox.outbound, "send_notification", fake_send)

    async def _seed(session: AsyncSession) -> None:
        for row in (
            NotificationAttempt(
                notification_class="system.alert",
                recipient="admin@example.org",
                subject="MailGuardian: Postfix is not running",
                text="body",
                dedupe_key="alert:postfix",
                created_at=utcnow(),
            ),
            NotificationAttempt(
                notification_class="security.account_change",
                recipient="alice@example.org",
                subject="MailGuardian: Your password was changed",
                text="body",
                created_at=utcnow(),
            ),
        ):
            session.add(row)

    run_db(_seed)
    summary = run_db(
        lambda session: outbox.drain(
            session, make_settings(notify_system_alerts_enabled=False)
        )
    )
    assert summary == {"sent": 1, "retrying": 0, "failed": 0, "superseded": 1}
    assert sent == ["MailGuardian: Your password was changed"]
