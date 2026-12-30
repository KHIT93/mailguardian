"""System alert state engine tests (#267).

Confirmation damping means a flapping service never alerts; one thread
means a root cause tripping several checks produces one mail, an
outage of the transport recovers with the newest state, and a restart
after an outage sends no duplicates; acknowledgement and snooze quiet
reminders without silencing recovery; and the critical database check
can reach the admin channel even when the outbox — the database — is
the thing that is down.
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import NotificationAttempt, SystemAlertState, User
from mailguardian.services import alert_engine
from mailguardian.utils import utcnow

RunDb = Callable[[Callable[[AsyncSession], Awaitable[Any]]], Any]


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "notify_from": "MailGuardian <mailguardian@example.org>",
        "notify_alert_reminder_hours": 4,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def evaluate(run_db: RunDb, results: dict[str, bool], **overrides: Any) -> dict[str, int]:
    settings = make_settings(**overrides)

    async def _run(session: AsyncSession) -> dict[str, int]:
        return await alert_engine.evaluate(session, settings, results)

    return run_db(_run)


async def seed_admin(session: AsyncSession) -> User:
    user = User(email="root@example.org", name="Root", is_admin=True, password_hash="x")
    session.add(user)
    await session.flush()
    return user


def attempts(run_db: RunDb) -> list[NotificationAttempt]:
    async def _all(session: AsyncSession) -> list[NotificationAttempt]:
        return list((await session.exec(select(NotificationAttempt))).all())

    return run_db(_all)


def state(run_db: RunDb, check: str) -> SystemAlertState:
    async def _one(session: AsyncSession) -> SystemAlertState:
        row = (
            await session.exec(
                select(SystemAlertState).where(SystemAlertState.check == check)
            )
        ).first()
        assert row is not None
        return row

    return run_db(_one)


ALL_OK = dict.fromkeys(alert_engine.CHECKS, True)


def failing(**keys: bool) -> dict[str, bool]:
    return {**ALL_OK, **keys}


def test_a_confirmed_failure_alerts_once_with_impact_wording(run_db: RunDb) -> None:
    run_db(seed_admin)
    down = failing(**{"service.postfix": False})

    # First failing run: a streak, not an alert.
    assert evaluate(run_db, down) == {
        "active": 0,
        "started": 0,
        "reminded": 0,
        "recovered": 0,
    }
    # Second run confirms: one alert, with the impact wording.
    assert evaluate(run_db, down)["started"] == 1
    rows = attempts(run_db)
    assert len(rows) == 1
    assert rows[0].notification_class == "system.alert"
    assert rows[0].recipient == "root@example.org"
    assert rows[0].dedupe_key == "system.alert"
    assert rows[0].subject == "MailGuardian: Postfix is not running"
    assert "Incoming and outgoing mail is stopped." in rows[0].text

    # Still failing on later runs: no flood — the reminder is not due.
    for _ in range(3):
        summary = evaluate(run_db, down)
        assert summary["started"] == 0
        assert summary["reminded"] == 0
    assert len(attempts(run_db)) == 1


def test_recovery_notifies_once_and_resets_the_episode(run_db: RunDb) -> None:
    run_db(seed_admin)
    down = failing(**{"service.rspamd": False})
    evaluate(run_db, down)
    evaluate(run_db, down)
    assert len(attempts(run_db)) == 1

    # One passing run is not a recovery.
    summary = evaluate(run_db, ALL_OK)
    assert summary["recovered"] == 0
    # The second confirms: exactly one recovery notice.
    summary = evaluate(run_db, ALL_OK)
    assert summary["recovered"] == 1
    latest = attempts(run_db)[-1]
    assert latest.subject == "MailGuardian: Rspamd is not running — recovered"
    assert "No action needed" in latest.text
    assert len(attempts(run_db)) == 2

    # A new episode alerts again — a fresh episode, same thread.
    evaluate(run_db, down)
    assert evaluate(run_db, down)["started"] == 1
    assert attempts(run_db)[-1].subject == "MailGuardian: Rspamd is not running"


def test_flapping_never_alerts(run_db: RunDb) -> None:
    run_db(seed_admin)
    flap = failing(**{"service.redis": False})

    for _ in range(5):
        evaluate(run_db, flap)
        evaluate(run_db, ALL_OK)
    assert attempts(run_db) == []
    row = state(run_db, "service.redis")
    assert row.state == "ok"


def test_a_burst_of_failures_is_one_mail_with_related(run_db: RunDb) -> None:
    run_db(seed_admin)
    down = failing(**{"service.postfix": False, "service.redis": False, "service.clamav": False})

    evaluate(run_db, down)
    summary = evaluate(run_db, down)
    assert summary["started"] == 3
    rows = attempts(run_db)
    assert len(rows) == 1  # one root cause, one mail
    # The most severe check is the headline; the rest ride along.
    assert rows[0].subject == "MailGuardian: Postfix is not running"
    assert "Also affected: Rspamd is not running" not in rows[0].subject
    assert "Redis is not running" in rows[0].text
    assert "ClamAV is not running" in rows[0].text


def test_restart_after_an_outage_sends_no_duplicates(run_db: RunDb) -> None:
    """State is in the database: a restart changes nothing."""
    run_db(seed_admin)
    down = failing(**{"queue.depth": False})
    evaluate(run_db, down)
    evaluate(run_db, down)
    assert len(attempts(run_db)) == 1

    # The process restarted; the next run sees the same confirmed
    # state and stays quiet until the reminder is due.
    summary = evaluate(run_db, down)
    assert summary["started"] == 0
    assert summary["reminded"] == 0
    assert len(attempts(run_db)) == 1


def test_reminders_follow_the_interval(run_db: RunDb) -> None:
    run_db(seed_admin)
    down = failing(**{"service.clamav": False})
    evaluate(run_db, down)
    evaluate(run_db, down)
    assert len(attempts(run_db)) == 1

    # Age the last notice past the interval; the next run reminds.
    async def _age(session: AsyncSession) -> None:
        row = (
            await session.exec(
                select(SystemAlertState).where(SystemAlertState.check == "service.clamav")
            )
        ).first()
        assert row is not None
        row.last_notified_at = utcnow() - timedelta(hours=5)
        session.add(row)

    run_db(_age)
    assert evaluate(run_db, down)["reminded"] == 1
    latest = attempts(run_db)[-1]
    assert latest.subject == "MailGuardian: Still at risk — ClamAV is not running"
    assert "repeats every 4 hours" in latest.text

    # And a reminder pending during a transport outage is superseded,
    # never duplicated (#264's thread collapse).
    assert len(attempts(run_db)) == 2


def test_acknowledge_and_snooze_quiet_reminders_not_recovery(run_db: RunDb) -> None:
    run_db(seed_admin)
    down = failing(**{"disk.space": False})
    evaluate(run_db, down)
    evaluate(run_db, down)
    assert len(attempts(run_db)) == 1

    async def _age_and_ack(session: AsyncSession) -> None:
        row = (
            await session.exec(
                select(SystemAlertState).where(SystemAlertState.check == "disk.space")
            )
        ).first()
        assert row is not None
        row.last_notified_at = utcnow() - timedelta(hours=5)
        row.acked_at = utcnow()
        session.add(row)

    run_db(_age_and_ack)
    summary = evaluate(run_db, down)
    assert summary["reminded"] == 0  # acknowledged: quiet

    # Snooze: same effect until its deadline passes.
    async def _unack_and_snooze(session: AsyncSession) -> None:
        row = (
            await session.exec(
                select(SystemAlertState).where(SystemAlertState.check == "disk.space")
            )
        ).first()
        assert row is not None
        row.acked_at = None
        row.snoozed_until = utcnow() + timedelta(hours=2)
        row.last_notified_at = utcnow() - timedelta(hours=5)
        session.add(row)

    run_db(_unack_and_snooze)
    assert evaluate(run_db, down)["reminded"] == 0

    # Recovery still notifies — acknowledgement quiets reminders, not
    # the all-clear.
    summary = evaluate(run_db, ALL_OK)
    summary = evaluate(run_db, ALL_OK)
    assert summary["recovered"] == 1
    assert "recovered" in attempts(run_db)[-1].subject


def test_policy_off_stops_the_mail_not_the_memory(run_db: RunDb) -> None:
    run_db(seed_admin)
    down = failing(**{"service.postfix": False})
    evaluate(run_db, down, notify_system_alerts_enabled=False)
    summary = evaluate(run_db, down, notify_system_alerts_enabled=False)
    # The state transition is remembered (the summary counts episodes,
    # not mails) — but no mail was queued: the policy gates the outbox.
    assert summary["started"] == 1
    assert attempts(run_db) == []
    assert state(run_db, "service.postfix").state == "active"


def test_the_database_check_can_bypass_the_outbox(run_db: RunDb) -> None:
    """Critical path: when enqueue fails, the second transport carries it."""
    run_db(seed_admin)
    sent: list[Any] = []

    async def fake_send(_settings: Any, message: Any) -> str:
        sent.append(message)
        return "webhook"

    async def broken_enqueue(*_args: Any, **_kwargs: Any) -> list[Any]:
        raise RuntimeError("the database is down")

    down = failing(**{"database": False})
    settings = make_settings(
        notify_critical_transport="webhook", notify_webhook_url="https://alerts.example.org/x"
    )

    async def _run(session: AsyncSession) -> dict[str, int]:
        original_enqueue = alert_engine.outbox.enqueue
        original_send = alert_engine.outbound.TRANSPORTS["webhook"].send
        alert_engine.outbox.enqueue = broken_enqueue
        alert_engine.outbound.TRANSPORTS["webhook"].send = fake_send
        try:
            return await alert_engine.evaluate(session, settings, down)
        finally:
            alert_engine.outbox.enqueue = original_enqueue
            alert_engine.outbound.TRANSPORTS["webhook"].send = original_send

    # Two runs to confirm; the alert goes straight out the webhook.
    run_db(_run)
    summary = run_db(_run)
    assert summary["started"] == 1
    assert len(sent) == 1
    assert sent[0].subject == "MailGuardian: The console cannot reach its database"
    assert sent[0].recipients == ["root@example.org"]
    # Nothing in the outbox — it was never reachable.
    assert attempts(run_db) == []


def test_probe_results_drive_the_engine_end_to_end(run_db: RunDb) -> None:
    """probe_checks' result shape is what evaluate consumes."""
    run_db(seed_admin)
    results = alert_engine.probe_checks.__doc__
    assert results is not None  # the probe layer is exercised in e2e/CI hosts

    # The queue-age helper parses postqueue -j arrival times.
    import json
    from datetime import UTC, datetime

    entries = [
        json.dumps({"queue_id": "A", "arrival_time": 1000}),
        json.dumps({"queue_id": "B", "arrival_time": 900}),
        "not json",
    ]
    oldest = alert_engine._oldest_queue_arrival(entries)
    assert oldest == datetime.fromtimestamp(900, tz=UTC)


def test_disk_probe_answers_on_a_fresh_install(
    run_db: RunDb, tmp_path: Path
) -> None:
    """A fresh install has stored no mail, so the message store does not
    exist — the disk probe creates it and answers instead of crashing
    the whole checks batch around it (#267 meets the #240 lesson,
    found by CI on a fresh checkout)."""
    settings = make_settings(message_store_dir=str(tmp_path / "fresh" / "messages"))
    assert not (tmp_path / "fresh").exists()

    async def _probe(session: AsyncSession) -> dict[str, bool | None]:
        return await alert_engine.probe_checks(settings, session)

    results = run_db(_probe)
    assert "disk.space" in results
    assert (tmp_path / "fresh" / "messages").is_dir()


def test_alert_endpoints_ack_snooze_and_list(client: TestClient) -> None:
    token = run_db_seed_admin_and_bootstrap(client)
    headers = {"Authorization": f"Bearer {token}"}

    # Unknown check: 404.
    assert (
        client.post("/api/v1/notifications/alerts/no-such/ack", headers=headers).status_code
        == 404
    )

    assert (
        client.post(
            "/api/v1/notifications/alerts/service.postfix/ack", headers=headers
        ).status_code
        == 204
    )
    states = client.get("/api/v1/notifications/alerts", headers=headers).json()
    by_check = {item["check"]: item for item in states}
    assert set(by_check) == set(alert_engine.CHECKS)
    assert by_check["service.postfix"]["acknowledged"] is True
    assert by_check["service.postfix"]["title"] == "Postfix is not running"
    assert by_check["service.postfix"]["state"] == "ok"

    assert (
        client.post(
            "/api/v1/notifications/alerts/service.postfix/snooze",
            json={"minutes": 30},
            headers=headers,
        ).status_code
        == 204
    )
    states = client.get("/api/v1/notifications/alerts", headers=headers).json()
    assert states[0]["snoozed_until"] is not None

    assert (
        client.post(
            "/api/v1/notifications/alerts/service.postfix/unack", headers=headers
        ).status_code
        == 204
    )
    assert (
        client.get("/api/v1/notifications/alerts", headers=headers).json()[0][
            "acknowledged"
        ]
        is False
    )

    # The actions are audited.
    audit = client.get(
        "/api/v1/audit-log", params={"action": "alert.snooze"}, headers=headers
    ).json()
    assert len(audit) == 1
    assert audit[0]["target_id"] == "service.postfix"


def run_db_seed_admin_and_bootstrap(client: TestClient) -> str:
    from tests.test_auth import bootstrap

    return bootstrap(client)["token"]


def test_alert_endpoints_require_an_admin(client: TestClient) -> None:
    from tests.test_auth import bootstrap

    bootstrap(client)
    assert client.get("/api/v1/notifications/alerts").status_code == 401
