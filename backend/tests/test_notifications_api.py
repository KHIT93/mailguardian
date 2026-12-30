"""Notification API tests (#262, #261, #264): transport discovery, the
test send, the catalogue and the delivery log endpoints."""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.api.v1 import notifications as notifications_api
from mailguardian.config import Settings
from mailguardian.services import outbound, outbox
from mailguardian.services.notification_templates import (
    AccountChangeContext,
    SignInAlertContext,
)
from mailguardian.services.outbound import OutboundError
from tests.test_auth import auth_headers, bootstrap

API = "/api/v1/notifications"

CATALOGUE_KEYS = {
    "security.account_change",
    "security.signin_alert",
    "system.alert",
    "node.offline",
    "quarantine.digest",
    "test.message",
}

# Seeds rows through the real enqueue path (run_db commits).
RunDb = Callable[[Callable[[AsyncSession], Awaitable[Any]]], Any]


def test_transport_discovery_requires_an_admin(client: TestClient) -> None:
    bootstrap(client)
    assert client.get(f"{API}/transports").status_code == 401


def test_catalogue_requires_an_admin(client: TestClient) -> None:
    bootstrap(client)
    assert client.get(f"{API}/classes").status_code == 401


def test_catalogue_lists_every_class_with_its_policy(
    client: TestClient,
) -> None:
    token = bootstrap(client)["token"]

    response = client.get(f"{API}/classes", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    by_key = {item["key"]: item for item in response.json()}
    assert set(by_key) == CATALOGUE_KEYS

    # Security notices: always on, no setting to flip, not switchable off.
    for key in ("security.account_change", "security.signin_alert"):
        assert by_key[key]["policy"] == "always-on"
        assert by_key[key]["enabled"] is True
        assert by_key[key]["setting"] is None
    # Both security notices, the alert engine and the digest are live
    # (#265–#267, #269); only node.offline remains, waiting on #240.
    for key in (
        "security.account_change",
        "security.signin_alert",
        "system.alert",
        "quarantine.digest",
    ):
        assert by_key[key]["status"] == "active"
    # The digest: the one opt-in class.
    assert by_key["quarantine.digest"]["policy"] == "toggleable"
    assert by_key["quarantine.digest"]["setting"] == "MG_NOTIFY_DIGEST_ENABLED"
    assert by_key["quarantine.digest"]["default_enabled"] is False
    # Only classes with a producer report active.
    assert by_key["test.message"]["status"] == "active"
    assert by_key["test.message"]["policy"] == "manual"
    for key in CATALOGUE_KEYS - {
        "test.message",
        "security.account_change",
        "security.signin_alert",
        "system.alert",
        "quarantine.digest",
    }:
        assert by_key[key]["status"] == "planned"


def test_catalogue_reflects_the_settings_toggles(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = bootstrap(client)["token"]
    settings = Settings(
        _env_file=None,
        notify_digest_enabled=True,
        notify_system_alerts_enabled=False,
    )
    monkeypatch.setattr(notifications_api, "get_settings", lambda: settings)

    response = client.get(f"{API}/classes", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    by_key = {item["key"]: item for item in response.json()}
    assert by_key["quarantine.digest"]["enabled"] is True
    assert by_key["system.alert"]["enabled"] is False
    # Security notices stay on regardless of any toggle.
    assert by_key["security.account_change"]["enabled"] is True


def test_transport_discovery_reports_availability(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = bootstrap(client)["token"]
    # A developer's backend/.env may configure a transport (Mailpit for
    # the preview script); discovery is asserted against the isolated
    # defaults, not whatever the local machine happens to run.
    monkeypatch.setattr(
        notifications_api, "get_settings", lambda: Settings(_env_file=None)
    )

    response = client.get(f"{API}/transports", headers=auth_headers(token))
    assert response.status_code == 200
    by_name = {item["name"]: item for item in response.json()}
    assert set(by_name) == {"local", "smtp", "sendgrid", "webhook"}
    assert by_name["local"] == {"name": "local", "available": True, "reason": None}
    assert by_name["smtp"]["available"] is False
    assert by_name["smtp"]["reason"] == "MG_NOTIFY_SMTP_HOST is not set"
    assert by_name["sendgrid"]["available"] is False
    assert by_name["webhook"]["available"] is False


def test_test_send_delivers_and_is_audited(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = bootstrap(client)["token"]
    seen: dict[str, Any] = {}

    async def fake_send(_settings: Any, message: Any) -> str:
        seen["recipients"] = list(message.recipients)
        seen["subject"] = message.subject
        return "local"

    monkeypatch.setattr(outbound, "send_notification", fake_send)

    response = client.post(
        f"{API}/test",
        json={"recipient": "alice@example.org"},
        headers=auth_headers(token),
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "transport": "local",
        "recipient": "alice@example.org",
    }
    assert seen["recipients"] == ["alice@example.org"]
    assert seen["subject"] == "MailGuardian: test message"

    audit = client.get(
        "/api/v1/audit-log", params={"action": "notification.test"}, headers=auth_headers(token)
    )
    assert audit.status_code == 200
    entries = audit.json()
    assert len(entries) == 1
    assert entries[0]["detail"]["transport"] == "local"
    assert entries[0]["detail"]["status"] == "sent"


def test_test_send_failure_returns_the_transport_reason(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = bootstrap(client)["token"]

    async def failing_send(*_args: Any) -> str:
        raise OutboundError("sendmail exited with 1: relaying denied")

    monkeypatch.setattr(outbound, "send_notification", failing_send)

    response = client.post(
        f"{API}/test",
        json={"recipient": "alice@example.org"},
        headers=auth_headers(token),
    )
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "delivery_failed"
    assert "relaying denied" in response.json()["detail"]["message"]

    audit = client.get(
        "/api/v1/audit-log", params={"action": "notification.test"}, headers=auth_headers(token)
    )
    entries = audit.json()
    assert len(entries) == 1
    assert entries[0]["detail"]["status"] == "failed"
    assert "relaying denied" in entries[0]["detail"]["error"]


def test_test_send_validates_the_recipient(client: TestClient) -> None:
    token = bootstrap(client)["token"]

    response = client.post(
        f"{API}/test",
        json={"recipient": "not-an-address"},
        headers=auth_headers(token),
    )
    assert response.status_code == 422


async def _seed_log(session: AsyncSession) -> None:
    """Two security rows and one failed system alert row."""
    from datetime import UTC, datetime

    from mailguardian.models import NotificationAttempt

    settings = Settings(_env_file=None, notify_from="MailGuardian <mg@example.org>")
    await outbox.enqueue(
        session,
        settings,
        notification_class="security.account_change",
        context=AccountChangeContext(
            summary="Your password was changed",
            when=datetime(2026, 12, 29, 14, 3, tzinfo=UTC),
            ip="203.0.113.7",
        ),
        recipients=["alice@example.org"],
    )
    await outbox.enqueue(
        session,
        settings,
        notification_class="security.signin_alert",
        context=SignInAlertContext(
            account_email="admin@example.org",
            summary="A sign-in from a new device",
            when=datetime(2026, 12, 29, 15, 0, tzinfo=UTC),
        ),
        recipients=["admin@example.org"],
    )
    # A terminal failure with its reason, straight into the log.
    session.add(
        NotificationAttempt(
            notification_class="system.alert",
            recipient="admin@example.org",
            subject="MailGuardian: Postfix is not running",
            text="body",
            status="failed",
            attempts=5,
            last_error="sendmail exited with 1: relaying denied",
        )
    )


def test_log_requires_an_admin(client: TestClient) -> None:
    bootstrap(client)
    assert client.get(f"{API}/log").status_code == 401


def test_log_lists_attempts_with_filters(
    client: TestClient, run_db: RunDb
) -> None:
    token = bootstrap(client)["token"]
    run_db(_seed_log)

    response = client.get(f"{API}/log", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    entries = response.json()
    assert len(entries) == 3  # newest first
    assert entries[0]["status"] == "failed"
    assert entries[0]["last_error"] == "sendmail exited with 1: relaying denied"
    assert entries[0]["template_version"] >= 1
    assert set(entries[0]) == {
        "uuid",
        "notification_class",
        "template_version",
        "recipient",
        "subject",
        "status",
        "attempts",
        "last_error",
        "dedupe_key",
        "created_at",
        "sent_at",
        "next_attempt_at",
    }

    by_class = client.get(
        f"{API}/log",
        params={"notification_class": "security.account_change"},
        headers=auth_headers(token),
    )
    assert [e["notification_class"] for e in by_class.json()] == [
        "security.account_change"
    ]

    by_recipient = client.get(
        f"{API}/log",
        params={"recipient": "admin@example.org"},
        headers=auth_headers(token),
    )
    assert {e["notification_class"] for e in by_recipient.json()} == {
        "security.signin_alert",
        "system.alert",
    }

    by_status = client.get(
        f"{API}/log",
        params={"attempt_status": "failed"},
        headers=auth_headers(token),
    )
    assert [e["status"] for e in by_status.json()] == ["failed"]
