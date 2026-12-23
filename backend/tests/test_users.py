"""User administration endpoint tests."""

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.test_auth import PASSWORD, auth_headers, bootstrap, enable_totp, login

API = "/api/v1/users"


def make_user(client: TestClient, admin_token: str, email: str) -> dict[str, Any]:
    response = client.post(
        API,
        json={"email": email, "password": PASSWORD, "name": email.split("@")[0]},
        headers=auth_headers(admin_token),
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_admin_can_create_and_list_users(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    headers = auth_headers(admin_token)

    created = make_user(client, admin_token, "alice@example.org")
    assert created["is_admin"] is False
    assert created["is_active"] is True

    listed = client.get(API, headers=headers).json()
    assert [u["email"] for u in listed] == ["root@example.org", "alice@example.org"]

    admins_only = client.get(f"{API}?is_admin=true", headers=headers).json()
    assert [u["email"] for u in admins_only] == ["root@example.org"]


def test_user_domains_lists_memberships(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    headers = auth_headers(admin_token)

    user = make_user(client, admin_token, "alice@example.org")
    alpha = client.post(
        "/api/v1/domains", json={"name": "alpha.example"}, headers=headers
    ).json()
    beta = client.post(
        "/api/v1/domains", json={"name": "beta.example"}, headers=headers
    ).json()
    client.post(
        f"/api/v1/domains/{alpha['uuid']}/members",
        json={"user_uuid": user["uuid"], "is_admin": True},
        headers=headers,
    )
    client.post(
        f"/api/v1/domains/{beta['uuid']}/members",
        json={"user_uuid": user["uuid"], "is_admin": False},
        headers=headers,
    )

    memberships = client.get(
        f"{API}/{user['uuid']}/domains", headers=headers
    ).json()
    assert [
        {"domain_name": m["domain_name"], "is_admin": m["is_admin"]}
        for m in memberships
    ] == [
        {"domain_name": "alpha.example", "is_admin": True},
        {"domain_name": "beta.example", "is_admin": False},
    ]

    missing = client.get(f"{API}/{uuid.uuid4()}/domains", headers=headers)
    assert missing.status_code == 404


def test_duplicate_email_rejected(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    duplicate = client.post(
        API,
        json={"email": "root@example.org", "password": PASSWORD},
        headers=auth_headers(admin_token),
    )
    assert duplicate.status_code == 409


def test_non_admin_forbidden(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    make_user(client, admin_token, "alice@example.org")
    user_token = login(client, "alice@example.org").json()["token"]

    assert client.get(API, headers=auth_headers(user_token)).status_code == 403
    assert client.post(
        API,
        json={"email": "bob@example.org", "password": PASSWORD},
        headers=auth_headers(user_token),
    ).status_code == 403


def test_admin_sets_password_directly(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    user = make_user(client, admin_token, "alice@example.org")

    response = client.patch(
        f"{API}/{user['uuid']}",
        json={"password": "brand new password"},
        headers=auth_headers(admin_token),
    )
    assert response.status_code == 200

    assert login(client, "alice@example.org").status_code == 401
    fresh = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.org", "password": "brand new password"},
    )
    assert fresh.status_code == 200


def test_admin_can_promote_user(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    user = make_user(client, admin_token, "alice@example.org")

    response = client.patch(
        f"{API}/{user['uuid']}", json={"is_admin": True}, headers=auth_headers(admin_token)
    )
    assert response.status_code == 200
    assert response.json()["is_admin"] is True

    user_token = login(client, "alice@example.org").json()["token"]
    assert client.get(API, headers=auth_headers(user_token)).status_code == 200


def test_admin_cannot_demote_or_deactivate_self(client: TestClient) -> None:
    admin = bootstrap(client)
    token, admin_uuid = admin["token"], admin["user"]["uuid"]

    demote = client.patch(
        f"{API}/{admin_uuid}", json={"is_admin": False}, headers=auth_headers(token)
    )
    assert demote.status_code == 400

    deactivate = client.delete(f"{API}/{admin_uuid}", headers=auth_headers(token))
    assert deactivate.status_code == 400


def test_deactivate_user_blocks_login(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    user = make_user(client, admin_token, "alice@example.org")

    deleted = client.delete(f"{API}/{user['uuid']}", headers=auth_headers(admin_token))
    assert deleted.status_code == 204

    blocked = login(client, "alice@example.org")
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "account_disabled"


def test_admin_resets_totp(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    user_token = login(client).json()["token"]
    user_uuid = client.get(
        "/api/v1/auth/me", headers=auth_headers(user_token)
    ).json()["user"]["uuid"]

    secret, _ = enable_totp(client, user_token)
    assert login(client).status_code == 401

    reset = client.delete(f"{API}/{user_uuid}/totp", headers=auth_headers(admin_token))
    assert reset.status_code == 204

    # password-only login works again without the second factor
    assert login(client).status_code == 200


def test_missing_user_returns_404(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    assert client.get(f"{API}/{uuid.uuid4()}", headers=auth_headers(admin_token)).status_code == 404
