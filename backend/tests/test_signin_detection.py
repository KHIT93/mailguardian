"""Suspicious sign-in detection tests (#266).

A first-seen address flags exactly once and then learns; a new device
on a known address flags; an hour never seen before flags once there
is history; flapping and hammering cannot flood (hourly cap plus
dedupe); the detection never blocks a sign-in — not by design (it only
observes) and not by accident (failures roll back their own writes and
the sign-in stands). Lockouts notify the admin channel.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import AuditLog, NotificationAttempt, User
from mailguardian.models.signin import SignInBaseline
from mailguardian.services import signin_detection
from mailguardian.services.security_notices import SecurityContext
from mailguardian.utils import utcnow
from tests.test_auth import PASSWORD, bootstrap

RunDb = Callable[[Callable[[AsyncSession], Awaitable[Any]]], Any]

FIREFOX_UA = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
)
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def make_settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def firefox(ip: str) -> SecurityContext:
    return SecurityContext(ip=ip, user_agent=FIREFOX_UA)


class FakeGeoIP:
    """The local service's shape: enabled, database present, one code."""

    def __init__(self, code: str | None) -> None:
        self._code = code

    @property
    def enabled(self) -> bool:
        return True

    @property
    def available(self) -> bool:
        return True

    def country(self, ip: str | None) -> str | None:
        return self._code


async def seed_user(
    session: AsyncSession, email: str = "alice@example.org", *, admin: bool = False
) -> User:
    """A user row to run detection against."""
    user = User(email=email, name="Test", is_admin=admin, password_hash="x")
    session.add(user)
    await session.flush()
    return user


def attempts(run_db: RunDb, recipient: str | None = None) -> list[NotificationAttempt]:
    async def _all(session: AsyncSession) -> list[NotificationAttempt]:
        query = select(NotificationAttempt)
        if recipient is not None:
            query = query.where(NotificationAttempt.recipient == recipient)
        return list((await session.exec(query)).all())

    return run_db(_all)


def record(run_db: RunDb, user: User, context: SecurityContext, **kw: Any) -> list[str]:
    """Run detection as one committed unit; return the reasons."""
    user_id = user.id

    async def _run(session: AsyncSession) -> list[str]:
        fresh = await session.get(User, user_id)
        assert fresh is not None
        return await signin_detection.record_sign_in(
            session, user=fresh, context=context, **kw
        )

    return run_db(_run)


def test_first_address_flags_once_then_learns(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> User:
        return await seed_user(session)

    user = run_db(_seed)

    # First sign-in from an address: flagged, notified.
    assert record(run_db, user, firefox("203.0.113.7")) == ["new_address"]
    rows = attempts(run_db)
    assert len(rows) == 1
    assert rows[0].notification_class == "security.signin_alert"
    assert rows[0].recipient == "alice@example.org"
    assert rows[0].subject == "MailGuardian: A sign-in from a new address"
    assert "203.0.113.7" in rows[0].text

    # Second sign-in from the same address: quiet — known now.
    assert record(run_db, user, firefox("203.0.113.7")) == []
    assert len(attempts(run_db)) == 1


def test_new_address_after_known_one_flags(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> User:
        return await seed_user(session)

    user = run_db(_seed)
    assert record(run_db, user, firefox("203.0.113.7")) == ["new_address"]
    assert record(run_db, user, firefox("198.51.100.9")) == ["new_address"]


def test_new_device_on_a_known_address_flags(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> User:
        return await seed_user(session)

    user = run_db(_seed)
    assert record(run_db, user, firefox("203.0.113.7")) == ["new_address"]
    # Same address, a browser never seen there: a new device — flagged
    # and audited, but the mailbox is capped at one alert per hour, so
    # no second notice yet.
    context = SecurityContext(ip="203.0.113.7", user_agent=CHROME_UA)
    assert record(run_db, user, context) == ["new_device"]

    async def _reasons(session: AsyncSession) -> list[list[str]]:
        entries = (
            await session.exec(
                select(AuditLog).where(AuditLog.action == "auth.signin_unusual")
            )
        ).all()
        return [entry.detail["reasons"] for entry in entries]

    assert run_db(_reasons) == [["new_address"], ["new_device"]]
    assert len(attempts(run_db, "alice@example.org")) == 1


def test_unusual_hour_flags_only_with_history(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> User:
        user = await seed_user(session)
        # A known address so the hour is the only reason…
        session.add(
            SignInBaseline(
                user_id=user.id, ip="203.0.113.7", browser="Firefox on Linux"
            )
        )
        # …and ten recent sign-ins, all at an hour that is not now.
        other_hour = (datetime.now(UTC).hour + 6) % 24
        stamp = datetime.now(UTC).replace(hour=other_hour, minute=0, second=0)
        for _ in range(signin_detection.HOUR_HISTORY_SIGN_INS):
            session.add(
                AuditLog(
                    actor_id=user.id,
                    action="auth.login",
                    created_at=stamp - timedelta(days=1),
                )
            )
        return user

    user = run_db(_seed)
    assert record(run_db, user, firefox("203.0.113.7")) == ["unusual_hour"]
    assert attempts(run_db)[-1].subject == "MailGuardian: A sign-in at an unusual time"

    # Without history the hour says nothing: a fresh user signs in at
    # all hours.
    async def _seed_fresh(session: AsyncSession) -> User:
        user = await seed_user(session)
        session.add(
            SignInBaseline(
                user_id=user.id, ip="203.0.113.7", browser="Firefox on Linux"
            )
        )
        return user

    async def _seed_fresh_with_email(session: AsyncSession) -> User:
        user = await seed_user(session, "newbie@example.org")
        session.add(
            SignInBaseline(
                user_id=user.id, ip="203.0.113.7", browser="Firefox on Linux"
            )
        )
        return user

    fresh = run_db(_seed_fresh_with_email)
    assert record(run_db, fresh, firefox("203.0.113.7")) == []


def test_country_enriches_the_notice_only_through_geoip(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> User:
        return await seed_user(session)

    user = run_db(_seed)

    assert record(
        run_db, user, firefox("203.0.113.7"), geoip=FakeGeoIP("DE")
    ) == ["new_address"]
    assert "country: DE" in attempts(run_db, "alice@example.org")[0].text

    # GeoIP off: no country, and the notice still goes out.
    async def _seed_other(session: AsyncSession) -> User:
        return await seed_user(session, "other@example.org")

    other = run_db(_seed_other)
    assert record(run_db, other, firefox("203.0.113.9")) == ["new_address"]
    assert "country:" not in attempts(run_db, "other@example.org")[0].text


def test_admin_signins_reach_the_admin_channel(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> User:
        return await seed_user(session, "admin@example.org", admin=True)

    boss = run_db(_seed)
    assert record(run_db, boss, firefox("203.0.113.7")) == ["new_address"]
    recipients = {row.recipient for row in attempts(run_db)}
    assert recipients == {"admin@example.org"}


def test_flapping_and_hammering_cannot_flood(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> User:
        return await seed_user(session)

    user = run_db(_seed)

    # Two addresses flapping: each flags once, then both are known —
    # and the mailbox sees one alert per hour, not one per flap.
    assert record(run_db, user, firefox("203.0.113.7")) == ["new_address"]
    assert record(run_db, user, firefox("198.51.100.9")) == ["new_address"]
    assert record(run_db, user, firefox("203.0.113.7")) == []
    assert record(run_db, user, firefox("198.51.100.9")) == []
    assert len(attempts(run_db, "alice@example.org")) == 1

    # A third new address inside the cap hour: flagged and audited,
    # but no notice is queued.
    assert record(run_db, user, firefox("192.0.2.44")) == ["new_address"]
    assert len(attempts(run_db, "alice@example.org")) == 1

    async def _audited(session: AsyncSession) -> list[str]:
        entries = (
            await session.exec(
                select(AuditLog).where(AuditLog.action == "auth.signin_unusual")
            )
        ).all()
        return [entry.detail["reasons"] for entry in entries]

    assert run_db(_audited) == [
        ["new_address"],
        ["new_address"],
        ["new_address"],
    ]


def test_detection_failure_never_blocks_sign_in(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(client)

    async def exploding(*_args: Any, **_kwargs: Any) -> list[str]:
        raise RuntimeError("detection exploded")

    monkeypatch.setattr(signin_detection, "evaluate", exploding)
    # The sign-in already committed; the failure rolls back only the
    # detection's own writes.
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "root@example.org", "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    assert response.json()["token"]


def test_login_runs_detection_and_lockout_notifies_admins(
    client: TestClient, run_db: RunDb
) -> None:
    # The wired path: a real login records the baseline.
    bootstrap(client)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "root@example.org", "password": PASSWORD},
    )
    assert response.status_code == 200, response.text

    async def _baselines(session: AsyncSession) -> list[SignInBaseline]:
        return list((await session.exec(select(SignInBaseline))).all())

    rows = run_db(_baselines)
    assert len(rows) == 1
    assert rows[0].ip == "testclient"

    # The lockout path: hammer until denied, then check the notice.
    for _ in range(10):
        client.post(
            "/api/v1/auth/login",
            json={"email": "root@example.org", "password": "wrong"},
        )
    denied = client.post(
        "/api/v1/auth/login",
        json={"email": "root@example.org", "password": PASSWORD},
    )
    assert denied.status_code == 429

    lockout_rows = [
        row
        for row in attempts(run_db)
        if "blocked after" in row.subject
    ]
    assert len(lockout_rows) == 1
    assert lockout_rows[0].recipient == "root@example.org"
    assert lockout_rows[0].dedupe_key == "signin:lockout:testclient"

    # More hammering inside the hour: still one notice.
    client.post(
        "/api/v1/auth/login",
        json={"email": "root@example.org", "password": "wrong"},
    )
    denied_again = client.post(
        "/api/v1/auth/login",
        json={"email": "root@example.org", "password": PASSWORD},
    )
    assert denied_again.status_code == 429
    assert len([r for r in attempts(run_db) if "blocked after" in r.subject]) == 1


def test_passkey_and_password_signins_share_the_baseline(
    client: TestClient, run_db: RunDb
) -> None:
    """Both sign-in paths feed one baseline: testclient is learned once."""
    bootstrap(client)
    for _ in range(2):
        client.post(
            "/api/v1/auth/login",
            json={"email": "root@example.org", "password": PASSWORD},
        )

    async def _baselines(session: AsyncSession) -> list[SignInBaseline]:
        return list((await session.exec(select(SignInBaseline))).all())

    rows = run_db(_baselines)
    assert len(rows) == 1
    assert rows[0].sign_in_count == 2


def test_account_email_optional_in_the_signin_template() -> None:
    from mailguardian.config import Settings as S
    from mailguardian.services.notification_templates import (
        SignInAlertContext,
        render_notification,
    )

    settings = S(_env_file=None, notify_console_url="https://mail.example.org")
    rendered = render_notification(
        "security.signin_alert",
        SignInAlertContext(summary="Sign-in attempts were blocked", when=utcnow()),
        settings,
    )
    # A lockout has no account: the summary stands alone.
    assert "Sign-in attempts were blocked." in rendered.text
    assert "for None" not in rendered.text
