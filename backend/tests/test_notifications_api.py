"""Notification API tests (#262): transport discovery and the test send."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from mailguardian.services import outbound
from mailguardian.services.outbound import OutboundError
from tests.test_auth import auth_headers, bootstrap

API = "/api/v1/notifications"


def test_transport_discovery_requires_an_admin(client: TestClient) -> None:
    bootstrap(client)
    assert client.get(f"{API}/transports").status_code == 401


def test_transport_discovery_reports_availability(
    client: TestClient,
) -> None:
    token = bootstrap(client)["token"]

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
    assert seen["subject"] == "MailGuardian test notification"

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
