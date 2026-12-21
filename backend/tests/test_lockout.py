"""Brute-force protection and audit-completeness tests."""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel.ext.asyncio.session import AsyncSession

import mailguardian.api.v1.auth as auth_module
from mailguardian.config import Settings
from mailguardian.models import WebauthnChallenge
from mailguardian.utils import utcnow
from tests.test_auth import PASSWORD, auth_headers, bootstrap

API = "/api/v1/auth"
AUDIT = "/api/v1/audit-log"

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

BAD_LOGIN = {"email": "root@example.org", "password": "wrong password"}


def lockout_settings(max_attempts: int) -> Settings:
    return Settings(
        _env_file=None,
        auth_max_failed_attempts=max_attempts,
        auth_lockout_minutes=15,
    )


def patch_lockout(
    monkeypatch: pytest.MonkeyPatch, max_attempts: int
) -> None:
    """Point both the audit lockout and the auth router at test settings."""
    import mailguardian.audit as audit_module

    settings = lockout_settings(max_attempts)
    monkeypatch.setattr(auth_module, "get_settings", lambda: settings)
    monkeypatch.setattr(audit_module, "get_settings", lambda: settings)


def test_lockout_denies_after_configured_failures(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three strikes from one IP; the fourth is denied even with the
    correct password, and the denial itself is audited."""
    admin = bootstrap(client)
    patch_lockout(monkeypatch, 3)

    for _ in range(3):
        response = client.post(f"{API}/login", json=BAD_LOGIN)
        assert response.status_code == 401

    # even valid credentials are denied while the IP is locked out
    denied = client.post(
        f"{API}/login", json={"email": "root@example.org", "password": PASSWORD}
    )
    assert denied.status_code == 429
    assert denied.json()["detail"]["code"] == "locked_out"

    # the denial is in the audit log (signed in before the lockout)
    lockouts = client.get(
        f"{AUDIT}?action=auth.lockout", headers=auth_headers(admin["token"])
    )
    assert lockouts.status_code == 200
    assert len(lockouts.json()) >= 1


def test_lockout_disabled_when_zero(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(client)
    patch_lockout(monkeypatch, 0)

    for _ in range(5):
        assert client.post(f"{API}/login", json=BAD_LOGIN).status_code == 401
    # no budget, no denial
    response = client.post(
        f"{API}/login", json={"email": "root@example.org", "password": PASSWORD}
    )
    assert response.status_code == 200


def test_lockout_expires_with_the_window(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    """Failures older than the window no longer count."""
    from datetime import timedelta

    from mailguardian.models import AuditLog

    bootstrap(client)
    patch_lockout(monkeypatch, 2)

    # two failures, but backdated beyond the lockout window
    async def seed(session: AsyncSession) -> None:
        for _ in range(2):
            session.add(
                AuditLog(
                    action="auth.login_failed",
                    ip="testclient",
                    created_at=utcnow() - timedelta(minutes=30),
                )
            )

    run_db(seed)

    response = client.post(
        f"{API}/login", json={"email": "root@example.org", "password": PASSWORD}
    )
    assert response.status_code == 200


def test_passkey_failure_is_audited(
    client: TestClient, run_db: SessionFn
) -> None:
    """A failed passkey completion lands in the audit log."""
    token = bootstrap(client)["token"]

    async def seed(session: AsyncSession) -> None:
        session.add(
            WebauthnChallenge(
                challenge="aGVsbG8",
                user_id=None,
                purpose="login",
                expires_at=utcnow() + timedelta(minutes=5),
            )
        )

    from datetime import timedelta

    run_db(seed)

    response = client.post(
        f"{API}/passkeys/login/finish",
        json={"credential": {"id": "not-a-real-key", "rawId": "", "type": "webauthn.get"}},
    )
    assert response.status_code == 401

    failures = client.get(
        f"{AUDIT}?action=auth.passkey_login_failed", headers=auth_headers(token)
    ).json()
    assert len(failures) == 1
    assert failures[0]["ip"] == "testclient"


def test_audit_log_paging_and_target_filter(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)

    # a few policy mutations on different target types
    client.post(
        "/api/v1/list-entries",
        json={"kind": "block", "entry_type": "domain", "value": "spam.example"},
        headers=headers,
    )
    client.post("/api/v1/domains", json={"name": "example.org"}, headers=headers)

    by_target = client.get(
        f"{AUDIT}?target_type=list_entry", headers=headers
    ).json()
    assert [e["action"] for e in by_target] == ["list.entry_created"]

    # paging: the newest page and the offset agree on order
    first_page = client.get(f"{AUDIT}?limit=3&offset=0", headers=headers).json()
    second_page = client.get(f"{AUDIT}?limit=3&offset=3", headers=headers).json()
    uuids = [e["created_at"] for e in first_page + second_page]
    assert uuids == sorted(uuids, reverse=True)
    assert not set(first_page[0].keys()) - {
        "created_at",
        "actor_uuid",
        "action",
        "target_type",
        "target_id",
        "detail",
        "ip",
    }
