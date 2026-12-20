"""Node endpoint tests."""

import uuid

from fastapi.testclient import TestClient

NODE_PAYLOAD = {
    "hostname": "mx1.example.org",
    "kind": "primary",
    "address": "10.0.0.1",
}


def test_create_and_list_nodes(client: TestClient) -> None:
    created = client.post("/api/v1/nodes", json=NODE_PAYLOAD)
    assert created.status_code == 201
    body = created.json()
    assert body["hostname"] == "mx1.example.org"
    assert body["enabled"] is True
    assert body["uuid"]

    listed = client.get("/api/v1/nodes")
    assert listed.status_code == 200
    assert [n["hostname"] for n in listed.json()] == ["mx1.example.org"]


def test_duplicate_hostname_rejected(client: TestClient) -> None:
    first = client.post("/api/v1/nodes", json=NODE_PAYLOAD)
    assert first.status_code == 201

    duplicate = client.post("/api/v1/nodes", json=NODE_PAYLOAD)
    assert duplicate.status_code == 409


def test_get_node_roundtrip(client: TestClient) -> None:
    created = client.post("/api/v1/nodes", json=NODE_PAYLOAD).json()

    fetched = client.get(f"/api/v1/nodes/{created['uuid']}")
    assert fetched.status_code == 200
    assert fetched.json()["uuid"] == created["uuid"]


def test_get_missing_node_returns_404(client: TestClient) -> None:
    response = client.get(f"/api/v1/nodes/{uuid.uuid4()}")
    assert response.status_code == 404
