"""Node endpoint tests: registration, fleet state, dispatch (#240)."""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import Node
from mailguardian.utils import utcnow
from tests.test_auth import auth_headers, bootstrap

API = "/api/v1/nodes"

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

NODE_PAYLOAD = {
    "hostname": "mx1.example.org",
    "kind": "primary",
    "address": "10.0.0.1",
}

AGENT_PAYLOAD = {
    "hostname": "mx2.example.org",
    "kind": "agent",
    "address": "10.0.0.2",
}

POSTQUEUE_SNAPSHOT = {
    "depth": 2,
    "oldest_age_minutes": 12.0,
    "entries": [
        {
            "queue_id": "3F2A1B9C4D5E",
            "queue_name": "deferred",
            "arrival_epoch": 1766000000.5,
            "arrival_time": "2025-12-17T09:33:20.500000Z",
            "message_size": 2048,
            "sender": "spammer@example.net",
            "recipients": [
                {"address": "victim@example.org", "delay_reason": "connection refused"}
            ],
        },
        {
            "queue_id": "9Z8Y7X!",
            "queue_name": "hold",
            "arrival_epoch": 1766000100.0,
            "arrival_time": "2025-12-17T09:35:00Z",
            "message_size": 128,
            "sender": "bounce@example.org",
            "recipients": [],
        },
    ],
}


async def seed_agent_report(session: AsyncSession) -> None:
    """Give the registered agent a heartbeat snapshot, as its task would."""
    node = (
        await session.exec(select(Node).where(Node.hostname == "mx2.example.org"))
    ).first()
    assert node is not None
    node.last_report = {"queue": POSTQUEUE_SNAPSHOT}
    node.last_seen_at = utcnow()
    session.add(node)


def _register(client: TestClient, payload: dict) -> dict:
    token = bootstrap(client)["token"]
    created = client.post(API, json=payload, headers=auth_headers(token))
    assert created.status_code == 201, created.text
    return {"token": token, "node": created.json()}


def test_create_and_list_nodes(client: TestClient) -> None:
    context = _register(client, NODE_PAYLOAD)
    body = context["node"]
    assert body["hostname"] == "mx1.example.org"
    assert body["enabled"] is True
    assert body["uuid"]
    # Fresh rows carry no fleet state yet.
    assert body["last_seen_at"] is None
    assert body["offline"] is False
    assert body["last_report"] == {}

    listed = client.get(API, headers=auth_headers(context["token"]))
    assert listed.status_code == 200
    assert [n["hostname"] for n in listed.json()] == ["mx1.example.org"]


def test_nodes_require_an_admin(client: TestClient) -> None:
    assert client.get(API).status_code == 401
    token = bootstrap(client)["token"]
    assert client.post(API, json=NODE_PAYLOAD, headers=auth_headers(token)).status_code == 201
    # Non-admin members never see the fleet.
    member = client.post(
        "/api/v1/users",
        json={"email": "member@example.org", "password": "longmemberpass1"},
        headers=auth_headers(token),
    )
    assert member.status_code == 201
    member_login = client.post(
        "/api/v1/auth/login",
        json={"email": "member@example.org", "password": "longmemberpass1"},
    ).json()
    assert client.get(API, headers=auth_headers(member_login["token"])).status_code == 403


def test_duplicate_hostname_rejected(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)
    assert client.post(API, json=NODE_PAYLOAD, headers=headers).status_code == 201

    duplicate = client.post(API, json=NODE_PAYLOAD, headers=headers)
    assert duplicate.status_code == 409


def test_invalid_kind_rejected(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    created = client.post(
        API, json={"hostname": "mx9.example.org", "kind": "scanner"}, headers=auth_headers(token)
    )
    assert created.status_code == 422


def test_get_node_roundtrip(client: TestClient) -> None:
    context = _register(client, NODE_PAYLOAD)

    fetched = client.get(
        f"{API}/{context['node']['uuid']}", headers=auth_headers(context["token"])
    )
    assert fetched.status_code == 200
    assert fetched.json()["uuid"] == context["node"]["uuid"]


def test_get_missing_node_returns_404(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    response = client.get(f"{API}/{uuid.uuid4()}", headers=auth_headers(token))
    assert response.status_code == 404


def test_update_node_enable_disable(client: TestClient) -> None:
    context = _register(client, AGENT_PAYLOAD)
    headers = auth_headers(context["token"])

    updated = client.patch(
        f"{API}/{context['node']['uuid']}",
        json={"enabled": False},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["enabled"] is False

    # A disabled node refuses dispatch.
    dispatch = client.post(
        f"{API}/{context['node']['uuid']}/policy-sync", headers=headers
    )
    assert dispatch.status_code == 409

    re_enabled = client.patch(
        f"{API}/{context['node']['uuid']}", json={"enabled": True}, headers=headers
    )
    assert re_enabled.json()["enabled"] is True


def test_update_nothing_is_rejected(client: TestClient) -> None:
    context = _register(client, NODE_PAYLOAD)
    response = client.patch(
        f"{API}/{context['node']['uuid']}", json={}, headers=auth_headers(context["token"])
    )
    assert response.status_code == 422


def test_queue_view_from_the_report(
    client: TestClient, run_db: SessionFn
) -> None:
    context = _register(client, AGENT_PAYLOAD)
    headers = auth_headers(context["token"])
    node_uuid = context["node"]["uuid"]

    # Before any heartbeat: not available, not an error.
    empty = client.get(f"{API}/{node_uuid}/queue", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["available"] is False

    # After a heartbeat wrote a queue snapshot.
    run_db(seed_agent_report)
    page = client.get(f"{API}/{node_uuid}/queue", headers=headers)
    assert page.status_code == 200
    body = page.json()
    assert body["available"] is True
    assert body["depth"] == 2
    assert [entry["queue_id"] for entry in body["entries"]] == [
        "3F2A1B9C4D5E",
        "9Z8Y7X!",
    ]


def test_dispatch_queue_action(client: TestClient) -> None:
    context = _register(client, AGENT_PAYLOAD)
    headers = auth_headers(context["token"])
    node_uuid = context["node"]["uuid"]

    dispatched = client.post(
        f"{API}/{node_uuid}/queue/3F2A1B9C4D5E/hold", headers=headers
    )
    assert dispatched.status_code == 202, dispatched.text
    command = dispatched.json()
    assert command["command"] == "queue.hold"
    assert command["payload"] == {"queue_id": "3F2A1B9C4D5E"}
    assert command["status"] == "pending"
    assert command["claimed_at"] is None

    commands = client.get(f"{API}/{node_uuid}/commands", headers=headers)
    assert commands.status_code == 200
    assert [row["uuid"] for row in commands.json()] == [command["uuid"]]

    # Malformed ids and unknown actions never reach the node.
    assert (
        client.post(
            f"{API}/{node_uuid}/queue/BAD*ID/hold", headers=headers
        ).status_code
        == 422
    )
    assert (
        client.post(f"{API}/{node_uuid}/queue/ABC123/purge", headers=headers).status_code
        == 422
    )


def test_dispatch_policy_sync(client: TestClient) -> None:
    context = _register(client, AGENT_PAYLOAD)
    headers = auth_headers(context["token"])

    dispatched = client.post(
        f"{API}/{context['node']['uuid']}/policy-sync", headers=headers
    )
    assert dispatched.status_code == 202
    assert dispatched.json()["command"] == "policy.sync"


def test_dispatch_audited(client: TestClient) -> None:
    context = _register(client, AGENT_PAYLOAD)
    headers = auth_headers(context["token"])
    client.post(
        f"{API}/{context['node']['uuid']}/queue/ABC123/delete", headers=headers
    )

    audit = client.get(
        "/api/v1/audit-log",
        params={"target_type": "node"},
        headers=headers,
    )
    actions = [entry["action"] for entry in audit.json()]
    assert "node.create" in actions
    assert "node.queue.delete" in actions
