"""Allow/block list and audit log endpoint tests."""

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.test_auth import PASSWORD, auth_headers, bootstrap, login

LISTS = "/api/v1/list-entries"
AUDIT = "/api/v1/audit-log"
DOMAINS = "/api/v1/domains"


def create_entry(
    client: TestClient, token: str, **payload: Any
) -> dict[str, Any]:
    response = client.post(LISTS, json=payload, headers=auth_headers(token))
    assert response.status_code == 201, response.text
    return response.json()


def test_create_and_filter_entries(client: TestClient) -> None:
    token = bootstrap(client)["token"]

    allow = create_entry(
        client, token, kind="allow", entry_type="sender", value="friend@example.net"
    )
    assert allow["value"] == "friend@example.net"
    block = create_entry(
        client, token, kind="block", entry_type="host", value="spammer.example.net"
    )
    assert block["kind"] == "block"

    all_entries = client.get(LISTS, headers=auth_headers(token)).json()
    assert len(all_entries) == 2

    allows = client.get(f"{LISTS}?kind=allow", headers=auth_headers(token)).json()
    assert [e["value"] for e in allows] == ["friend@example.net"]

    hosts = client.get(
        f"{LISTS}?entry_type=host", headers=auth_headers(token)
    ).json()
    assert [e["value"] for e in hosts] == ["spammer.example.net"]


def test_duplicate_entry_rejected(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    payload = {"kind": "block", "entry_type": "domain", "value": "spam.example"}

    create_entry(client, token, **payload)
    duplicate = client.post(LISTS, json=payload, headers=auth_headers(token))
    assert duplicate.status_code == 409


def test_value_validation_per_entry_type(client: TestClient) -> None:
    token = bootstrap(client)["token"]

    bad_sender = client.post(
        LISTS,
        json={"kind": "allow", "entry_type": "sender", "value": "not-an-address"},
        headers=auth_headers(token),
    )
    assert bad_sender.status_code == 422

    bad_domain = client.post(
        LISTS,
        json={"kind": "block", "entry_type": "domain", "value": "not a domain"},
        headers=auth_headers(token),
    )
    assert bad_domain.status_code == 422

    good_ip = create_entry(
        client, token, kind="block", entry_type="host", value="203.0.113.7"
    )
    assert good_ip["value"] == "203.0.113.7"


def test_domain_scoped_entry(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    domain = client.post(
        DOMAINS, json={"name": "example.org"}, headers=auth_headers(token)
    ).json()

    scoped = create_entry(
        client,
        token,
        kind="allow",
        entry_type="sender",
        value="friend@example.net",
        domain_uuid=domain["uuid"],
    )
    assert scoped["uuid"]

    # the same global entry is still allowed — different scope
    global_entry = create_entry(
        client, token, kind="allow", entry_type="sender", value="friend@example.net"
    )
    assert global_entry["uuid"]

    # scoped listing only shows the scoped one
    scoped_list = client.get(
        f"{LISTS}?domain_uuid={domain['uuid']}", headers=auth_headers(token)
    ).json()
    assert [e["uuid"] for e in scoped_list] == [scoped["uuid"]]

    # unknown domain scope is rejected
    missing = client.post(
        LISTS,
        json={
            "kind": "allow",
            "entry_type": "sender",
            "value": "other@example.net",
            "domain_uuid": str(uuid.uuid4()),
        },
        headers=auth_headers(token),
    )
    assert missing.status_code == 404


def test_delete_entry(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    entry = create_entry(
        client, token, kind="block", entry_type="domain", value="spam.example"
    )

    deleted = client.delete(f"{LISTS}/{entry['uuid']}", headers=auth_headers(token))
    assert deleted.status_code == 204
    assert client.get(LISTS, headers=auth_headers(token)).json() == []
    assert client.delete(f"{LISTS}/{uuid.uuid4()}", headers=auth_headers(token)).status_code == 404


def test_entry_actions_are_audit_logged(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    entry = create_entry(
        client, token, kind="block", entry_type="host", value="203.0.113.7"
    )
    client.delete(f"{LISTS}/{entry['uuid']}", headers=auth_headers(token))

    log = client.get(f"{AUDIT}?action=list.entry_created", headers=auth_headers(token))
    assert log.status_code == 200
    assert len(log.json()) == 1

    deleted = client.get(f"{AUDIT}?action=list.entry_deleted", headers=auth_headers(token))
    assert [e["detail"]["value"] for e in deleted.json()] == ["203.0.113.7"]


def test_audit_log_lists_sign_ins_and_filters_by_actor(client: TestClient) -> None:
    admin = bootstrap(client)

    # a fresh sign-in lands in the log
    token = login(client).json()["token"]

    entries = client.get(AUDIT, headers=auth_headers(token)).json()
    actions = [e["action"] for e in entries]
    assert "auth.login" in actions

    by_actor = client.get(
        f"{AUDIT}?actor_uuid={admin['user']['uuid']}", headers=auth_headers(token)
    ).json()
    assert all(e["actor_uuid"] == admin["user"]["uuid"] for e in by_actor)


def test_non_admin_forbidden(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    client.post(
        "/api/v1/users",
        json={"email": "alice@example.org", "password": PASSWORD},
        headers=auth_headers(admin_token),
    )
    user_token = login(client, "alice@example.org").json()["token"]

    assert client.get(LISTS, headers=auth_headers(user_token)).status_code == 403
    assert client.get(AUDIT, headers=auth_headers(user_token)).status_code == 403
