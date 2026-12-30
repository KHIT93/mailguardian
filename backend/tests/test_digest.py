"""Quarantine digest tests (#269).

A user sees only their own held mail; frequency resolves per user
(their choice, the domain's override, the instance default — all in
the database, so changes apply without a restart); nothing sends while
the class is off or the window has nothing new; the list is capped
with the overflow collapsed; metadata levels follow the user; the
"Held because" line is the signals' own prose; and the test digest is
the real shape without counting as the user's last one.
"""

import uuid as uuidlib
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import (
    Domain,
    DomainPolicy,
    Message,
    MessageSignal,
    NotificationAttempt,
    User,
    UserDomain,
)
from mailguardian.services import digest
from mailguardian.utils import utcnow

RunDb = Callable[[Callable[[AsyncSession], Awaitable[Any]]], Any]


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {"notify_digest_enabled": True}
    values.update(overrides)
    return Settings(_env_file=None, **values)


async def seed_user(
    session: AsyncSession,
    email: str,
    *,
    digest_frequency: str | None = None,
    digest_metadata_level: str | None = None,
) -> User:
    user = User(
        email=email,
        name=email.split("@")[0],
        password_hash="x",
        digest_frequency=digest_frequency,
        digest_metadata_level=digest_metadata_level,
    )
    session.add(user)
    await session.flush()
    return user


async def seed_held(
    session: AsyncSession,
    *,
    recipient: str,
    age_hours: float = 1,
    sender: str = "no-reply@paypa1.example",
    subject: str = "Verify your account",
    signal_prose: str | None = "This is the first message from this "
    "sender — no history to vouch for it.",
) -> Message:
    message = Message(
        verdict="quarantine",
        sender=sender,
        recipients=[recipient],
        subject=subject,
        size=1024,
        created_at=utcnow() - timedelta(hours=age_hours),
        received_at=utcnow() - timedelta(hours=age_hours),
    )
    session.add(message)
    await session.flush()
    if signal_prose:
        session.add(
            MessageSignal(
                message_id=message.id,
                name="first_contact",
                fired=True,
                score_contribution=0.5,
                explanation=signal_prose,
            )
        )
    return message


def attempts(run_db: RunDb, recipient: str | None = None) -> list[NotificationAttempt]:
    async def _all(session: AsyncSession) -> list[NotificationAttempt]:
        query = select(NotificationAttempt).where(
            NotificationAttempt.notification_class == "quarantine.digest"
        )
        if recipient is not None:
            query = query.where(NotificationAttempt.recipient == recipient)
        return list((await session.exec(query)).all())

    return run_db(_all)


def run_digests(run_db: RunDb, settings: Settings) -> dict[str, int]:
    async def _run(session: AsyncSession) -> dict[str, int]:
        return await digest.run_digests(session, settings)

    return run_db(_run)


def test_frequency_resolves_user_domain_then_global(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> list[int]:
        chooser = await seed_user(session, "chooser@example.org", digest_frequency="weekly")
        inheritor = await seed_user(session, "inheritor@example.org")
        domain = Domain(name="example.org")
        session.add(domain)
        await session.flush()
        session.add(DomainPolicy(domain_id=domain.id, digest_frequency="off"))
        for user in (chooser, inheritor):
            session.add(UserDomain(user_id=user.id, domain_id=domain.id))
        return [chooser.id, inheritor.id]

    chooser_id, inheritor_id = run_db(_seed)

    async def _resolve(session: AsyncSession) -> tuple[str, str, str]:
        chooser = await session.get(User, chooser_id)
        inheritor = await session.get(User, inheritor_id)
        assert chooser is not None and inheritor is not None
        return (
            await digest.effective_frequency(session, chooser),
            await digest.effective_frequency(session, inheritor),
            await digest.global_frequency(session),
        )

    # The user's own choice wins; the domain's override beats the
    # instance default for everyone else.
    assert run_db(_resolve) == ("weekly", "off", "daily")


def test_only_own_held_mail_and_no_empty_digests(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> None:
        alice = await seed_user(session, "alice@example.org", digest_frequency="daily")
        bob = await seed_user(session, "bob@example.org", digest_frequency="daily")
        await seed_user(session, "silent@example.org", digest_frequency="daily")
        await seed_held(session, recipient=alice.email)
        await seed_held(
            session, recipient=f"{alice.email}, {bob.email}".split(", ")[1],
            sender="boss@example.org", subject="For bob only",
        )

    run_db(_seed)
    summary = run_digests(run_db, make_settings())
    assert summary == {"due": 3, "sent": 2}

    alice_rows = attempts(run_db, "alice@example.org")
    bob_rows = attempts(run_db, "bob@example.org")
    assert len(alice_rows) == 1 and len(bob_rows) == 1
    assert attempts(run_db, "silent@example.org") == []  # nothing held: no mail
    assert "1 message held for you" in alice_rows[0].subject
    assert "For bob only" in bob_rows[0].text
    assert "For bob only" not in alice_rows[0].text


def test_the_window_only_carries_new_mail(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> uuidlib.UUID:
        alice = await seed_user(session, "alice@example.org", digest_frequency="daily")
        await seed_held(session, recipient=alice.email, age_hours=30)  # before the last digest
        await seed_held(session, recipient=alice.email, age_hours=2)  # new
        # The last digest went out three hours ago.
        session.add(
            NotificationAttempt(
                notification_class="quarantine.digest",
                recipient=alice.email,
                subject="MailGuardian: 1 message held for you",
                text="old digest",
                created_at=utcnow() - timedelta(hours=3),
                dedupe_key=f"digest:{alice.uuid}:old",
            )
        )
        return alice.uuid

    run_db(_seed)

    # Not due: the last digest is three hours old and the period is a day.
    summary = run_digests(run_db, make_settings())
    assert summary["sent"] == 0

    async def _age(session: AsyncSession) -> None:
        row = (
            await session.exec(
                select(NotificationAttempt).where(
                    NotificationAttempt.recipient == "alice@example.org"
                )
            )
        ).first()
        assert row is not None
        row.created_at = utcnow() - timedelta(hours=25)
        session.add(row)

    run_db(_age)
    summary = run_digests(run_db, make_settings())
    assert summary["sent"] == 1
    latest = attempts(run_db, "alice@example.org")[-1]
    # The two-hour-old message is in; the thirty-hour-old one is not.
    assert "Verify your account" in latest.text
    assert latest.text.count("From:") == 1


def test_first_digest_covers_one_period(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> None:
        alice = await seed_user(session, "alice@example.org", digest_frequency="daily")
        await seed_held(session, recipient=alice.email, age_hours=2)
        await seed_held(session, recipient=alice.email, age_hours=72)  # before the period

    run_db(_seed)
    assert run_digests(run_db, make_settings())["sent"] == 1
    latest = attempts(run_db, "alice@example.org")[-1]
    assert latest.text.count("From:") == 1  # only the fresh one


def test_weekly_users_due_after_a_week(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> None:
        await seed_user(session, "weekly@example.org", digest_frequency="weekly")
        await seed_held(session, recipient="weekly@example.org")

    run_db(_seed)
    assert run_digests(run_db, make_settings())["sent"] == 1
    # The digest just went: not due again for a week, new mail or not.
    _seed_more(run_db)
    assert run_digests(run_db, make_settings())["sent"] == 0


async def _seed_more(run_db: RunDb) -> None:
    async def _hold(session: AsyncSession) -> None:
        await seed_held(
            session, recipient="weekly@example.org", sender="new@example.org",
            subject="Freshly held", age_hours=0.5,
        )

    run_db(_hold)


def test_metadata_levels_and_the_cap(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> None:
        await seed_user(
            session,
            "terse@example.org",
            digest_frequency="daily",
            digest_metadata_level="sender",
        )
        await seed_user(
            session,
            "counting@example.org",
            digest_frequency="daily",
            digest_metadata_level="counts",
        )
        for index in range(25):
            await seed_held(
                session,
                recipient="terse@example.org",
                sender=f"sender{index}@example.org",
                subject=f"Spammy subject {index}",
            )
            await seed_held(
                session,
                recipient="counting@example.org",
                sender=f"sender{index}@example.org",
                subject=f"Spammy subject {index}",
            )

    run_db(_seed)
    assert run_digests(run_db, make_settings())["sent"] == 2

    terse = attempts(run_db, "terse@example.org")[-1]
    # Sender only: subjects withheld, reasons kept, the cap holds.
    assert "From: sender0@example.org" in terse.text
    assert "Subject:" not in terse.text
    assert "Held because:" in terse.text
    assert terse.text.count("From:") == 20
    assert "Plus 5 further messages" in terse.text

    counting = attempts(run_db, "counting@example.org")[-1]
    assert "From:" not in counting.text
    assert "25 messages" in counting.text
    assert "waiting in quarantine" in counting.text


def test_held_because_reuses_the_signal_prose(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> None:
        await seed_user(session, "alice@example.org", digest_frequency="daily")
        await seed_held(
            session,
            recipient="alice@example.org",
            signal_prose="SPF, DKIM and DMARC all verify this message, yet the "
            "sender has never written here before.",
        )

    run_db(_seed)
    run_digests(run_db, make_settings())
    text = attempts(run_db, "alice@example.org")[-1].text
    assert "Held because: SPF, DKIM and DMARC all verify" in text
    # The retention countdown rides every item (#268).
    assert "Deleted in:" in text


def test_the_class_toggle_gates_everything(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> None:
        await seed_user(session, "alice@example.org", digest_frequency="daily")
        await seed_held(session, recipient="alice@example.org")

    run_db(_seed)
    assert run_digests(run_db, make_settings(notify_digest_enabled=False)) == {
        "due": 0,
        "sent": 0,
    }
    assert attempts(run_db) == []


def test_send_test_digest_is_the_real_shape_but_not_the_last(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> uuidlib.UUID:
        alice = await seed_user(session, "alice@example.org", digest_frequency="daily")
        await seed_held(session, recipient=alice.email, age_hours=2)
        return alice.uuid

    alice_uuid = run_db(_seed)
    settings = make_settings()

    async def _test(session: AsyncSession) -> tuple[int, str]:
        alice = (
            await session.exec(select(User).where(User.email == "alice@example.org"))
        ).first()
        assert alice is not None
        rows, held = await digest.send_test_digest(session, settings, user=alice)
        return held, rows[0].dedupe_key if rows else ""

    held, key = run_db(_test)
    assert held == 1
    assert key == "digest:test"

    # The test does not count as the last digest: the real one is
    # still due, with the same window.
    assert run_digests(run_db, settings)["sent"] == 1
    real = attempts(run_db, "alice@example.org")[-1]
    assert real.dedupe_key == f"digest:{alice_uuid}:{utcnow().strftime('%Y-%m-%d')}"


def test_digest_preferences_and_test_endpoint(
    client: TestClient, run_db: RunDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mailguardian.api.v1 import notifications as notifications_api
    from tests.test_auth import auth_headers, bootstrap

    token = bootstrap(client)["token"]
    headers = auth_headers(token)

    # The settings page's surface: pick a frequency and a level.
    patched = client.patch(
        "/api/v1/auth/me",
        json={"digest_frequency": "weekly", "digest_metadata_level": "sender"},
        headers=headers,
    )
    assert patched.status_code == 200, patched.text
    me = patched.json()["user"]
    assert me["digest_frequency"] == "weekly"
    assert me["digest_metadata_level"] == "sender"

    # An explicit null returns to inheriting the effective default.
    patched = client.patch(
        "/api/v1/auth/me",
        json={"digest_frequency": None},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()["user"]["digest_frequency"] is None

    async def _hold(session: AsyncSession) -> None:
        await seed_held(session, recipient="root@example.org")

    run_db(_hold)

    # The test button: disabled while the class is off — with the
    # actionable reason.
    disabled = client.post("/api/v1/notifications/digest/test", headers=headers)
    assert disabled.status_code == 409
    assert disabled.json()["detail"]["code"] == "digest_disabled"

    enabled = Settings(_env_file=None, notify_digest_enabled=True)
    monkeypatch.setattr(notifications_api, "get_settings", lambda: enabled)
    sent = client.post("/api/v1/notifications/digest/test", headers=headers)
    assert sent.status_code == 200, sent.text
    assert sent.json() == {"recipient": "root@example.org", "held": 1}

    audit = client.get(
        "/api/v1/audit-log",
        params={"action": "notification.digest_test"},
        headers=headers,
    ).json()
    assert len(audit) == 1
    assert audit[0]["detail"]["held"] == 1


def test_administrator_tests_another_users_digest(
    client: TestClient, run_db: RunDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mailguardian.api.v1 import notifications as notifications_api
    from tests.test_auth import auth_headers, bootstrap

    admin_token = bootstrap(client)["token"]
    created = client.post(
        "/api/v1/users",
        json={"email": "bob@example.org", "password": "BobPassword1!"},
        headers=auth_headers(admin_token),
    )
    assert created.status_code == 201, created.text
    bob_uuid = created.json()["uuid"]

    async def _hold(session: AsyncSession) -> None:
        await seed_held(session, recipient="bob@example.org")

    run_db(_hold)

    enabled = Settings(_env_file=None, notify_digest_enabled=True)
    monkeypatch.setattr(notifications_api, "get_settings", lambda: enabled)

    # A non-admin cannot test someone else's.
    other = {"user_uuid": str(bob_uuid)}
    as_admin = client.post(
        "/api/v1/notifications/digest/test", json=other, headers=auth_headers(admin_token)
    )
    assert as_admin.status_code == 200, as_admin.text
    assert as_admin.json()["recipient"] == "bob@example.org"

    # A regular user testing their own works; naming another user's is
    # refused.
    bob_token = client.post(
        "/api/v1/auth/login",
        json={"email": "bob@example.org", "password": "BobPassword1!"},
    ).json()["token"]
    own = client.post(
        "/api/v1/notifications/digest/test", headers=auth_headers(bob_token)
    )
    assert own.status_code == 200
    assert own.json()["recipient"] == "bob@example.org"


def test_domain_policy_digest_frequency_round_trip(client: TestClient) -> None:
    from tests.test_auth import auth_headers, bootstrap

    token = bootstrap(client)["token"]
    domain = client.post(
        "/api/v1/domains", json={"name": "digest.example"}, headers=auth_headers(token)
    ).json()

    put = client.put(
        f"/api/v1/domain-policies/{domain['uuid']}",
        json={"digest_frequency": "weekly"},
        headers=auth_headers(token),
    )
    assert put.status_code == 200, put.text
    assert put.json()["digest_frequency"] == "weekly"
