"""Long-lived API token tests (#244): create, use, list, revoke."""

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import ApiToken
from mailguardian.security import API_TOKEN_PREFIX, hash_token
from tests.test_auth import PASSWORD, auth_headers, bootstrap, login

TOKENS = "/api/v1/auth/api-tokens"
SessionFn = Callable[[AsyncSession], Awaitable[Any]]


def test_create_list_use_and_revoke_token(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    headers = auth_headers(admin_token)

    created = client.post(TOKENS, json={"name": "laptop"}, headers=headers)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["token"].startswith(API_TOKEN_PREFIX)
    assert body["name"] == "laptop"
    assert body["last_used_at"] is None

    listed = client.get(TOKENS, headers=headers).json()
    assert len(listed) == 1
    assert listed[0]["uuid"] == body["uuid"]
    assert "token" not in listed[0]

    me = client.get("/api/v1/auth/me", headers=auth_headers(body["token"]))
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "root@example.org"

    after_use = client.get(TOKENS, headers=headers).json()
    assert after_use[0]["last_used_at"] is not None

    revoked = client.delete(f"{TOKENS}/{body['uuid']}", headers=headers)
    assert revoked.status_code == 204
    assert (
        client.get("/api/v1/auth/me", headers=auth_headers(body["token"])).status_code
        == 401
    )
    assert client.get(TOKENS, headers=headers).json() == []


def test_token_lifecycle_is_audited(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)

    created = client.post(TOKENS, json={"name": "ci"}, headers=headers).json()
    client.delete(f"{TOKENS}/{created['uuid']}", headers=headers)

    created_log = client.get(
        "/api/v1/audit-log", params={"action": "auth.api_token_created"}, headers=headers
    ).json()
    assert len(created_log) == 1
    assert created_log[0]["detail"] == {"name": "ci"}

    revoked_log = client.get(
        "/api/v1/audit-log", params={"action": "auth.api_token_revoked"}, headers=headers
    ).json()
    assert len(revoked_log) == 1
    assert revoked_log[0]["target_id"] == created["uuid"]


def test_tokens_are_owner_scoped(client: TestClient) -> None:
    admin_headers = auth_headers(bootstrap(client)["token"])
    client.post(
        "/api/v1/users",
        json={"email": "member@example.org", "password": PASSWORD},
        headers=admin_headers,
    )
    member_token = login(client, email="member@example.org").json()["token"]
    member_headers = auth_headers(member_token)

    admin_token = client.post(
        TOKENS, json={"name": "admin-cli"}, headers=admin_headers
    ).json()
    assert client.get(TOKENS, headers=member_headers).json() == []
    assert (
        client.delete(
            f"{TOKENS}/{admin_token['uuid']}", headers=member_headers
        ).status_code
        == 404
    )


def test_token_validation_and_revocation_unknown(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)

    blank = client.post(TOKENS, json={"name": "   "}, headers=headers)
    assert blank.status_code == 422

    unknown = client.delete(
        f"{TOKENS}/00000000-0000-0000-0000-000000000000", headers=headers
    )
    assert unknown.status_code == 404

    invalid = client.get("/api/v1/auth/me", headers=auth_headers("mg_not-a-token"))
    assert invalid.status_code == 401


def test_only_token_hash_is_stored(
    client: TestClient, run_db: Callable[[SessionFn], Any]
) -> None:
    headers = auth_headers(bootstrap(client)["token"])
    created = client.post(TOKENS, json={"name": "hashed"}, headers=headers).json()

    async def stored(session: AsyncSession) -> list[str]:
        rows = (await session.exec(select(ApiToken))).all()
        return [row.token_hash for row in rows]

    hashes = run_db(stored)
    assert hashes == [hash_token(created["token"])]
    assert created["token"] not in hashes


def test_token_for_deactivated_user_is_rejected(client: TestClient) -> None:
    admin_headers = auth_headers(bootstrap(client)["token"])
    created_user = client.post(
        "/api/v1/users",
        json={"email": "member@example.org", "password": PASSWORD},
        headers=admin_headers,
    ).json()
    member_token = login(client, email="member@example.org").json()["token"]
    api_token = client.post(
        TOKENS, json={"name": "laptop"}, headers=auth_headers(member_token)
    ).json()["token"]
    assert client.get(
        "/api/v1/auth/me", headers=auth_headers(api_token)
    ).status_code == 200

    assert (
        client.delete(
            f"/api/v1/users/{created_user['uuid']}", headers=admin_headers
        ).status_code
        == 204
    )
    assert client.get(
        "/api/v1/auth/me", headers=auth_headers(api_token)
    ).status_code == 401
