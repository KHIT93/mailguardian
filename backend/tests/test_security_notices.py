"""Security-event notice tests (#265).

Every account-security action — self-service or by an administrator —
records the request's IP and user-agent in the audit log and queues
the always-on account-change notification, which renders both. The
browser label is derived locally; nothing here talks to a transport.
"""

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import NotificationAttempt, WebauthnCredential
from mailguardian.services import security_notices
from mailguardian.services.security_notices import friendly_browser
from tests.test_auth import PASSWORD, auth_headers, bootstrap

API = "/api/v1/auth"

# The TestClient's host; what request.client.host resolves to.
TESTCLIENT_IP = "testclient"

FIREFOX_LINUX = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
)

RunDb = Callable[[Callable[[AsyncSession], Awaitable[Any]]], Any]


@pytest.mark.parametrize(
    ("user_agent", "expected"),
    [
        (FIREFOX_LINUX, "Firefox on Linux"),
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "Chrome on Windows",
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0",
            "Edge on Windows",
        ),
        (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
            "Safari on macOS",
        ),
        (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 "
            "Mobile/15E148 Safari/604.1",
            "Safari on iPhone",
        ),
        (
            "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
            "Chrome on Android",
        ),
        (
            "Mozilla/5.0 (Linux; Android 14; SM-S918B) "
            "AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/25.0 "
            "Chrome/121.0.0.0 Mobile Safari/537.36",
            "Samsung Internet on Android",
        ),
        (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 OPR/112.0.0.0",
            "Opera on Linux",
        ),
        # Unrecognized strings are honest, not guessed: an API client's
        # identity in a security notice is exactly what a reader wants.
        ("python-httpx/0.28.1", "python-httpx/0.28.1"),
        ("curl/8.5.0", "curl/8.5.0"),
        (None, None),
        ("", None),
    ],
)
def test_friendly_browser_labels(user_agent: str | None, expected: str | None) -> None:
    assert friendly_browser(user_agent) == expected


def attempts(run_db: RunDb) -> list[NotificationAttempt]:
    async def _all(session: AsyncSession) -> list[NotificationAttempt]:
        return list((await session.exec(select(NotificationAttempt))).all())

    return run_db(_all)


def latest_attempt(run_db: RunDb) -> NotificationAttempt:
    rows = attempts(run_db)
    assert rows, "expected a queued notification attempt"
    return rows[-1]


def audit_entry(client: TestClient, token: str, action: str) -> dict[str, Any]:
    response = client.get(
        "/api/v1/audit-log", params={"action": action}, headers=auth_headers(token)
    )
    assert response.status_code == 200
    entries = response.json()
    assert entries, f"expected an audit entry for {action}"
    return entries[-1]


def with_browser(headers: dict[str, str]) -> dict[str, str]:
    return {**headers, "User-Agent": FIREFOX_LINUX}


def test_password_change_records_context_and_notifies(
    client: TestClient, run_db: RunDb
) -> None:
    token = bootstrap(client)["token"]
    headers = with_browser(auth_headers(token))

    response = client.patch(
        f"{API}/me",
        json={"current_password": PASSWORD, "new_password": "NewPassword1!"},
        headers=headers,
    )
    assert response.status_code == 200, response.text

    entry = audit_entry(client, token, "user.self_update")
    assert entry["ip"] == TESTCLIENT_IP
    assert entry["detail"]["user_agent"] == FIREFOX_LINUX
    assert entry["detail"]["password_changed"] is True

    attempt = latest_attempt(run_db)
    assert attempt.notification_class == "security.account_change"
    assert attempt.recipient == "root@example.org"
    assert attempt.status == "pending"
    assert attempt.subject == "MailGuardian: Your password was changed"
    # The notification renders both halves of the context (#263).
    assert "Firefox on Linux" in attempt.text
    assert TESTCLIENT_IP in attempt.text


def test_profile_update_without_password_change_stays_quiet(
    client: TestClient, run_db: RunDb
) -> None:
    token = bootstrap(client)["token"]
    response = client.patch(f"{API}/me", json={"name": "Root"}, headers=auth_headers(token))
    assert response.status_code == 200
    assert attempts(run_db) == []


def test_totp_enable_and_disable_notify(
    client: TestClient, run_db: RunDb
) -> None:
    import pyotp

    token = bootstrap(client)["token"]
    headers = with_browser(auth_headers(token))
    secret = client.post(f"{API}/totp/register", headers=headers).json()["secret"]

    verified = client.post(
        f"{API}/totp/verify", json={"code": pyotp.TOTP(secret).now()}, headers=headers
    )
    assert verified.status_code == 200, verified.text
    assert latest_attempt(run_db).subject == "MailGuardian: Your TOTP authenticator was enabled"

    entry = audit_entry(client, token, "auth.totp_enabled")
    assert entry["ip"] == TESTCLIENT_IP
    assert entry["detail"]["user_agent"] == FIREFOX_LINUX

    disabled = client.post(
        f"{API}/totp/disable", json={"code": pyotp.TOTP(secret).now()}, headers=headers
    )
    assert disabled.status_code == 204
    assert (
        latest_attempt(run_db).subject
        == "MailGuardian: Your TOTP authenticator was disabled"
    )
    assert audit_entry(client, token, "auth.totp_disabled")["detail"]["user_agent"] == (
        FIREFOX_LINUX
    )


def test_recovery_code_regeneration_notifies(
    client: TestClient, run_db: RunDb
) -> None:
    token = bootstrap(client)["token"]
    headers = with_browser(auth_headers(token))

    response = client.post(
        f"{API}/recovery-codes", json={"password": PASSWORD}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert latest_attempt(run_db).subject == "MailGuardian: Your recovery codes were regenerated"
    entry = audit_entry(client, token, "auth.recovery_codes_regenerated")
    assert entry["ip"] == TESTCLIENT_IP
    assert entry["detail"]["user_agent"] == FIREFOX_LINUX


def test_passkey_removal_notifies(client: TestClient, run_db: RunDb) -> None:
    token = bootstrap(client)["token"]
    headers = with_browser(auth_headers(token))

    async def _seed_passkey(session: AsyncSession) -> WebauthnCredential:
        credential = WebauthnCredential(
            user_id=1,  # the bootstrapped first user
            credential_id=b"credential-id",
            public_key=b"public-key",
            sign_count=0,
            label="YubiKey",
        )
        session.add(credential)
        return credential

    credential = run_db(_seed_passkey)
    response = client.delete(f"{API}/passkeys/{credential.uuid}", headers=headers)
    assert response.status_code == 204
    assert latest_attempt(run_db).subject == "MailGuardian: A passkey was removed from your account"
    entry = audit_entry(client, token, "auth.passkey_deleted")
    assert entry["ip"] == TESTCLIENT_IP
    assert entry["detail"]["user_agent"] == FIREFOX_LINUX


def test_passkey_registration_notifies(
    client: TestClient, run_db: RunDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The add path, with the WebAuthn verification stubbed out.

    The ceremony itself is browser territory; the wiring under test is
    the audit context and the notification, which need the endpoint to
    complete against a fake verification.
    """
    from mailguardian.api.v1 import auth as auth_module

    token = bootstrap(client)["token"]
    headers = with_browser(auth_headers(token))
    monkeypatch.setattr(
        auth_module,
        "verify_registration_response",
        lambda **_kwargs: SimpleNamespace(
            credential_id=b"new-credential", credential_public_key=b"key", sign_count=0
        ),
    )

    assert client.post(f"{API}/passkeys/register/begin", headers=headers).status_code == 200
    finished = client.post(
        f"{API}/passkeys/register/finish", json={"credential": {}}, headers=headers
    )
    assert finished.status_code == 201, finished.text
    assert latest_attempt(run_db).subject == "MailGuardian: A passkey was added to your account"
    entry = audit_entry(client, token, "auth.passkey_registered")
    assert entry["ip"] == TESTCLIENT_IP
    assert entry["detail"]["user_agent"] == FIREFOX_LINUX


def test_administrator_security_actions_notify_the_affected_user(
    client: TestClient, run_db: RunDb
) -> None:
    """Admin password set, TOTP reset and passkey reset reach the user."""
    token = bootstrap(client)["token"]
    headers = with_browser(auth_headers(token))

    created = client.post(
        "/api/v1/users",
        json={"email": "bob@example.org", "password": "BobPassword1!", "name": "Bob"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    bob_uuid = created.json()["uuid"]

    updated = client.patch(
        f"/api/v1/users/{bob_uuid}", json={"password": "NewBobPassword1!"}, headers=headers
    )
    assert updated.status_code == 200
    assert latest_attempt(run_db).subject == (
        "MailGuardian: An administrator set a new password for your account"
    )
    assert latest_attempt(run_db).recipient == "bob@example.org"
    assert audit_entry(client, token, "user.password_set")["detail"]["user_agent"] == (
        FIREFOX_LINUX
    )

    # Give Bob a TOTP enrollment and a passkey for the admin resets.
    async def _seed_bob(session: AsyncSession) -> None:
        from mailguardian.models import RecoveryCode, User

        bob = (await session.exec(select(User).where(User.email == "bob@example.org"))).first()
        assert bob is not None
        bob.totp_secret = "JBSWY3DPEHPK3PXP"
        bob.totp_enabled = True
        session.add(bob)
        session.add(RecoveryCode(user_id=bob.id, code_hash="x"))
        session.add(
            WebauthnCredential(
                user_id=bob.id, credential_id=b"c", public_key=b"k", sign_count=0
            )
        )

    run_db(_seed_bob)

    assert client.delete(f"/api/v1/users/{bob_uuid}/totp", headers=headers).status_code == 204
    assert latest_attempt(run_db).subject == (
        "MailGuardian: An administrator reset your TOTP authenticator"
    )
    assert audit_entry(client, token, "user.totp_reset")["ip"] == TESTCLIENT_IP

    assert (
        client.delete(f"/api/v1/users/{bob_uuid}/passkeys", headers=headers).status_code
        == 204
    )
    assert latest_attempt(run_db).subject == (
        "MailGuardian: An administrator removed all passkeys from your account"
    )
    assert audit_entry(client, token, "user.passkeys_reset")["detail"]["user_agent"] == (
        FIREFOX_LINUX
    )

    # Every admin action notified Bob — never the admin's own address.
    recipients = {row.recipient for row in attempts(run_db)}
    assert recipients == {"bob@example.org"}


def test_distinct_changes_never_collapse(client: TestClient, run_db: RunDb) -> None:
    """Each change is its own event: no dedupe key, one mail each."""
    token = bootstrap(client)["token"]
    headers = with_browser(auth_headers(token))

    client.patch(
        f"{API}/me",
        json={"current_password": PASSWORD, "new_password": "NewPassword1!"},
        headers=headers,
    )
    client.post(f"{API}/recovery-codes", json={"password": "NewPassword1!"}, headers=headers)

    rows = attempts(run_db)
    assert len(rows) == 2
    assert all(row.dedupe_key is None for row in rows)
    assert security_notices.friendly_browser(FIREFOX_LINUX) == "Firefox on Linux"
