"""Domain Policy and symbol endpoint tests."""

import json
import uuid
from typing import Any

from fastapi.testclient import TestClient

from mailguardian.api.deps import get_rspamd_controller_client
from mailguardian.services.rspamd import RspamdActionThreshold, RspamdSymbolDef
from tests.conftest import FakeRedis
from tests.test_auth import auth_headers, bootstrap

DOMAINS = "/api/v1/domains"
POLICIES = "/api/v1/domain-policies"
SYMBOLS = "/api/v1/symbols"


class FakeController:
    """Stand-in for the Rspamd controller client."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def symbols(self) -> list[Any]:
        self.calls.append("symbols")
        return [
            RspamdSymbolDef(
                group="bayes", symbol="BAYES_SPAM", weight=3.0, description="Bayes spam"
            ),
            RspamdSymbolDef(group="rbl", symbol="RBL_SPAMHAUS", weight=2.0),
        ]

    async def action_thresholds(self) -> list[Any]:
        self.calls.append("actions")
        return [
            RspamdActionThreshold(action="greylist", value=4.0),
            RspamdActionThreshold(action="add header", value=6.0),
            RspamdActionThreshold(action="reject", value=15.0),
        ]

    async def aclose(self) -> None:
        pass


def test_symbols_and_thresholds_read_from_controller(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    controller = FakeController()
    client.app.dependency_overrides[get_rspamd_controller_client] = lambda: controller
    headers = auth_headers(token)

    groups = client.get(SYMBOLS, headers=headers).json()
    assert [g["group"] for g in groups] == ["bayes", "rbl"]
    assert groups[0]["rules"][0] == {
        "symbol": "BAYES_SPAM",
        "weight": 3.0,
        "description": "Bayes spam",
    }

    thresholds = client.get(f"{SYMBOLS}/thresholds", headers=headers).json()
    assert thresholds["actions"] == [
        {"action": "greylist", "value": 4.0},
        {"action": "add header", "value": 6.0},
        {"action": "reject", "value": 15.0},
    ]
    assert controller.calls == ["symbols", "actions"]


def test_upsert_get_and_delete_policy(
    client: TestClient, fake_redis: FakeRedis
) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)
    domain = client.post(DOMAINS, json={"name": "example.org"}, headers=headers).json()

    # no policy yet: the domain inherits the defaults
    missing = client.get(f"{POLICIES}/{domain['uuid']}", headers=headers)
    assert missing.status_code == 404
    assert client.get(POLICIES, headers=headers).json() == []

    # set one: thresholds and a symbol weight override
    payload = {
        "reject_score": 12.5,
        "add_header_score": 4.0,
        "quarantine_score": 10.0,
        "greylist_score": None,
        "symbol_scores": {"BAYES_SPAM": 2.5},
    }
    upserted = client.put(f"{POLICIES}/{domain['uuid']}", json=payload, headers=headers)
    assert upserted.status_code == 200, upserted.text
    body = upserted.json()
    assert body["domain_name"] == "example.org"
    assert body["reject_score"] == 12.5
    assert body["symbol_scores"] == {"BAYES_SPAM": 2.5}

    # the live settings blob is rendered immediately
    blob = json.loads(fake_redis.strings["mg:setting:domain:example.org"])
    assert blob == {
        "actions": {"reject": 12.5, "add header": 4.0, "quarantine": 10.0},
        "symbols": {"BAYES_SPAM": 2.5},
    }

    # list and single read agree
    listed = client.get(POLICIES, headers=headers).json()
    assert [p["domain_uuid"] for p in listed] == [domain["uuid"]]
    fetched = client.get(f"{POLICIES}/{domain['uuid']}", headers=headers).json()
    assert fetched["reject_score"] == 12.5

    # replacing the policy re-renders the blob
    cleared = client.put(
        f"{POLICIES}/{domain['uuid']}",
        json={"symbol_scores": {}},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert "mg:setting:domain:example.org" not in fake_redis.strings

    # deleting removes the row and the blob
    deleted = client.delete(f"{POLICIES}/{domain['uuid']}", headers=headers)
    assert deleted.status_code == 204
    assert client.get(f"{POLICIES}/{domain['uuid']}", headers=headers).status_code == 404


def test_policy_actions_are_audit_logged(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)
    domain = client.post(DOMAINS, json={"name": "example.org"}, headers=headers).json()

    client.put(
        f"{POLICIES}/{domain['uuid']}",
        json={"reject_score": 9.0},
        headers=headers,
    )
    client.delete(f"{POLICIES}/{domain['uuid']}", headers=headers)

    log = client.get(
        "/api/v1/audit-log?action=domain.policy_updated", headers=headers
    ).json()
    assert len(log) == 1
    assert log[0]["detail"]["reject_score"] == 9.0
    deleted = client.get(
        "/api/v1/audit-log?action=domain.policy_deleted", headers=headers
    ).json()
    assert [e["target_id"] for e in deleted] == [domain["uuid"]]


def test_policy_for_unknown_domain_404(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    response = client.put(
        f"{POLICIES}/{uuid.uuid4()}",
        json={"reject_score": 9.0},
        headers=auth_headers(token),
    )
    assert response.status_code == 404


def test_symbols_require_authentication(client: TestClient) -> None:
    bootstrap(client)
    # No session: the console never even reaches the Rspamd call.
    assert client.get(SYMBOLS).status_code == 401
