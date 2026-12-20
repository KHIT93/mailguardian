"""Domain administration endpoint tests."""

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.test_auth import PASSWORD, auth_headers, bootstrap, login

API = "/api/v1/domains"


def create_domain(
    client: TestClient, token: str, name: str, **extra: Any
) -> dict[str, Any]:
    response = client.post(
        API, json={"name": name, **extra}, headers=auth_headers(token)
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_user(client: TestClient, admin_token: str, email: str) -> dict[str, Any]:
    response = client.post(
        "/api/v1/users",
        json={"email": email, "password": PASSWORD},
        headers=auth_headers(admin_token),
    )
    assert response.status_code == 201
    return response.json()


def test_create_list_and_duplicate_domains(client: TestClient) -> None:
    token = bootstrap(client)["token"]

    created = create_domain(client, token, "Example.ORG")
    assert created["name"] == "example.org"  # normalized
    assert created["outbound_enabled"] is False

    duplicate = client.post(
        API, json={"name": "example.org"}, headers=auth_headers(token)
    )
    assert duplicate.status_code == 409

    invalid = client.post(API, json={"name": "not a domain"}, headers=auth_headers(token))
    assert invalid.status_code == 422

    listed = client.get(API, headers=auth_headers(token)).json()
    assert [d["name"] for d in listed] == ["example.org"]


def test_outbound_settings_and_ip_validation(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    domain = create_domain(client, token, "example.org")

    updated = client.patch(
        f"{API}/{domain['uuid']}",
        json={"outbound_enabled": True, "allowed_outbound_ips": ["10.0.0.1", "2001:db8::1"]},
        headers=auth_headers(token),
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["outbound_enabled"] is True
    assert body["allowed_outbound_ips"] == ["10.0.0.1", "2001:db8::1"]

    bad = client.patch(
        f"{API}/{domain['uuid']}",
        json={"allowed_outbound_ips": ["999.999.1.1"]},
        headers=auth_headers(token),
    )
    assert bad.status_code == 422


def test_membership_lifecycle(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    domain = create_domain(client, token, "example.org")
    user = make_user(client, token, "alice@example.org")

    added = client.post(
        f"{API}/{domain['uuid']}/members",
        json={"user_uuid": user["uuid"], "is_admin": True},
        headers=auth_headers(token),
    )
    assert added.status_code == 201
    assert added.json()["is_admin"] is True

    duplicate = client.post(
        f"{API}/{domain['uuid']}/members",
        json={"user_uuid": user["uuid"]},
        headers=auth_headers(token),
    )
    assert duplicate.status_code == 409

    members = client.get(f"{API}/{domain['uuid']}/members", headers=auth_headers(token))
    assert [m["user"]["email"] for m in members.json()] == ["alice@example.org"]

    # the membership shows up in the user's own profile
    user_token = login(client, "alice@example.org").json()["token"]
    me = client.get("/api/v1/auth/me", headers=auth_headers(user_token)).json()
    assert me["domains"][0]["domain_name"] == "example.org"
    assert me["domains"][0]["is_admin"] is True

    removed = client.delete(
        f"{API}/{domain['uuid']}/members/{user['uuid']}", headers=auth_headers(token)
    )
    assert removed.status_code == 204
    again = client.delete(
        f"{API}/{domain['uuid']}/members/{user['uuid']}", headers=auth_headers(token)
    )
    assert again.status_code == 404


def test_delete_domain_clears_references(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    domain = create_domain(client, token, "example.org")
    user = make_user(client, token, "alice@example.org")
    client.post(
        f"{API}/{domain['uuid']}/members",
        json={"user_uuid": user["uuid"]},
        headers=auth_headers(token),
    )

    deleted = client.delete(f"{API}/{domain['uuid']}", headers=auth_headers(token))
    assert deleted.status_code == 204
    assert client.get(f"{API}/{domain['uuid']}", headers=auth_headers(token)).status_code == 404

    # recreating the same domain works after deletion
    assert create_domain(client, token, "example.org")["name"] == "example.org"


def test_non_admin_forbidden(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    make_user(client, token, "alice@example.org")
    user_token = login(client, "alice@example.org").json()["token"]

    assert client.get(API, headers=auth_headers(user_token)).status_code == 403
    assert client.post(
        API, json={"name": "example.org"}, headers=auth_headers(user_token)
    ).status_code == 403


def test_missing_domain_returns_404(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    assert client.get(f"{API}/{uuid.uuid4()}", headers=auth_headers(token)).status_code == 404
