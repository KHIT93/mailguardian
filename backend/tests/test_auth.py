"""Auth endpoint tests: bootstrap, login, TOTP, recovery codes, passkeys."""

from collections.abc import Awaitable, Callable
from typing import Any

import pyotp
from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import AuditLog

API = "/api/v1/auth"
PASSWORD = "correct horse battery staple"

SessionFn = Callable[[AsyncSession], Awaitable[Any]]


def bootstrap(client: TestClient, email: str = "root@example.org") -> dict[str, Any]:
    response = client.post(
        f"{API}/bootstrap", json={"email": email, "password": PASSWORD, "name": "Root"}
    )
    assert response.status_code == 201, response.text
    return response.json()


def login(
    client: TestClient, email: str = "root@example.org", **extra: Any
) -> Any:
    payload = {"email": email, "password": PASSWORD, **extra}
    return client.post(f"{API}/login", json=payload)


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def enable_totp(client: TestClient, token: str) -> tuple[str, list[str]]:
    """Enable TOTP for the token's user; return (secret, recovery codes)."""
    headers = auth_headers(token)
    secret = client.post(f"{API}/totp/register", headers=headers).json()["secret"]
    code = pyotp.TOTP(secret).now()
    codes = client.post(
        f"{API}/totp/verify", json={"code": code}, headers=headers
    ).json()["codes"]
    return secret, codes


def test_first_run_flag_flips_once_an_admin_exists(client: TestClient) -> None:
    fresh = client.get(f"{API}/first-run")
    assert fresh.status_code == 200
    assert fresh.json() == {"needs_bootstrap": True}

    bootstrap(client)

    after = client.get(f"{API}/first-run")
    assert after.json() == {"needs_bootstrap": False}


def test_bootstrap_creates_first_admin_once(client: TestClient) -> None:
    body = bootstrap(client)
    assert body["user"]["is_admin"] is True
    assert body["token"]

    again = client.post(
        f"{API}/bootstrap", json={"email": "other@example.org", "password": PASSWORD}
    )
    assert again.status_code == 403


def test_login_success_and_me(client: TestClient) -> None:
    bootstrap(client)

    response = login(client)
    assert response.status_code == 200
    assert response.json()["token"]

    me = client.get(f"{API}/me", headers=auth_headers(response.json()["token"]))
    assert me.status_code == 200
    body = me.json()
    assert body["user"]["email"] == "root@example.org"
    assert body["domains"] == []


def test_login_wrong_password_audited(
    client: TestClient, run_db: Callable[[SessionFn], Any]
) -> None:
    bootstrap(client)

    response = client.post(
        f"{API}/login",
        json={"email": "root@example.org", "password": "wrong password"},
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_credentials"

    async def failed_actions(session: AsyncSession) -> list[str]:
        rows = (await session.exec(
            select(AuditLog).where(AuditLog.action == "auth.login_failed")
        )).all()
        return [row.action for row in rows]

    assert run_db(failed_actions) == ["auth.login_failed"]


def test_totp_flow(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    secret, _ = enable_totp(client, token)

    missing = login(client)
    assert missing.status_code == 401
    assert missing.json()["detail"]["code"] == "mfa_required"

    bad = login(client, totp_code="000000")
    assert bad.status_code == 401
    assert bad.json()["detail"]["code"] == "mfa_invalid"

    good = login(client, totp_code=pyotp.TOTP(secret).now())
    assert good.status_code == 200


def test_totp_disable_restores_password_login(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    secret, _ = enable_totp(client, token)
    assert login(client).status_code == 401

    invalid = client.post(
        f"{API}/totp/disable", json={"code": "000000"}, headers=auth_headers(token)
    )
    assert invalid.status_code == 400

    disabled = client.post(
        f"{API}/totp/disable",
        json={"code": pyotp.TOTP(secret).now()},
        headers=auth_headers(token),
    )
    assert disabled.status_code == 204

    assert login(client).status_code == 200


def test_recovery_code_is_single_use(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    _, codes = enable_totp(client, token)
    assert codes

    first = login(client, recovery_code=codes[0])
    assert first.status_code == 200

    reused = login(client, recovery_code=codes[0])
    assert reused.status_code == 401


def test_recovery_code_regeneration_requires_password(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    _, codes = enable_totp(client, token)

    wrong = client.post(
        f"{API}/recovery-codes", json={"password": "wrong"}, headers=auth_headers(token)
    )
    assert wrong.status_code == 400

    regenerated = client.post(
        f"{API}/recovery-codes", json={"password": PASSWORD}, headers=auth_headers(token)
    ).json()["codes"]
    assert regenerated and regenerated != codes


def test_password_change_via_profile(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)

    wrong = client.patch(
        f"{API}/me",
        json={"current_password": "nope", "new_password": "new password 123"},
        headers=headers,
    )
    assert wrong.status_code == 400

    ok = client.patch(
        f"{API}/me",
        json={"current_password": PASSWORD, "new_password": "new password 123"},
        headers=headers,
    )
    assert ok.status_code == 200

    assert login(client).status_code == 401
    fresh = client.post(
        f"{API}/login",
        json={"email": "root@example.org", "password": "new password 123"},
    )
    assert fresh.status_code == 200


def test_logout_revokes_session(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)

    assert client.get(f"{API}/me", headers=headers).status_code == 200
    assert client.post(f"{API}/logout", headers=headers).status_code == 204
    assert client.get(f"{API}/me", headers=headers).status_code == 401


def test_passkey_ceremonies_reject_garbage(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)

    begin = client.post(f"{API}/passkeys/register/begin", headers=headers)
    assert begin.status_code == 200
    assert "challenge" in begin.json()

    finish = client.post(
        f"{API}/passkeys/register/finish",
        json={"credential": {"id": "not-a-credential"}},
        headers=headers,
    )
    assert finish.status_code == 400

    login_begin = client.post(
        f"{API}/passkeys/login/begin", json={"email": "root@example.org"}
    )
    assert login_begin.status_code == 401  # no passkeys registered yet
