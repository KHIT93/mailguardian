"""Learn loop tests: controller routing, stat parsing, feedback endpoint."""

import asyncio
from typing import Any

import httpx
from fastapi.testclient import TestClient

from mailguardian.api.deps import get_rspamd_controller_client
from mailguardian.services.rspamd import RspamdClient, make_rspamd_client
from tests.test_auth import auth_headers, bootstrap

LEARN = "/api/v1/learn/stats"

STAT_RESPONSE = {
    "version": "3.10.0",
    "auth": "ok",
    "uptime": 3600,
    "clean": 12,
    "probable": 3,
    "greylist": 1,
    "reject": 5,
    "soft_reject": 0,
    "scanned": 21,
    "learned": 7,
    "read_only": False,
    "config_id": "abc",
    "actions": {"reject": 5, "add header": 3, "greylist": 1, "no action": 12},
    "statfiles": [
        {
            "symbol": "BAYES_SPAM",
            "type": "redis",
            "revision": 5,
            "used": 0,
            "total": 1204,
            "size": 0,
            "languages": 0,
            "users": 1,
        },
        {
            "symbol": "BAYES_HAM",
            "type": "redis",
            "revision": 2,
            "used": 0,
            "total": 310,
            "size": 0,
            "languages": 0,
            "users": 1,
        },
    ],
}


def test_stat_parses_bayes_feedback() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/stat"
        assert request.headers["Password"] == "secret"
        return httpx.Response(200, json=STAT_RESPONSE)

    client: RspamdClient = make_rspamd_client(
        base_url="http://rspamd.test",
        password="secret",
        transport=httpx.MockTransport(handler),
    )

    async def run() -> Any:
        try:
            return await client.stat()
        finally:
            await client.aclose()

    stat = asyncio.run(run())
    assert stat.version == "3.10.0"
    assert stat.learned == 7
    assert stat.scanned == 21
    assert stat.actions["reject"] == 5
    assert [s.symbol for s in stat.statfiles] == ["BAYES_SPAM", "BAYES_HAM"]
    assert stat.statfiles[0].revision == 5


class StatController:
    """Stand-in controller client returning canned statistics."""

    async def stat(self) -> Any:
        from mailguardian.services.rspamd import RspamdStat, RspamdStatfile

        return RspamdStat(
            version="3.10.0",
            scanned=21,
            learned=7,
            actions={"reject": 5},
            statfiles=[
                RspamdStatfile(symbol="BAYES_SPAM", revision=5, total=1204),
                RspamdStatfile(symbol="BAYES_HAM", revision=2, total=310),
            ],
        )

    async def aclose(self) -> None:
        pass


def test_learn_stats_endpoint(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    client.app.dependency_overrides[get_rspamd_controller_client] = (
        lambda: StatController()
    )

    response = client.get(LEARN, headers=auth_headers(token))
    assert response.status_code == 200
    assert response.json() == {
        "rspamd_version": "3.10.0",
        "learned_total": 7,
        "scanned_total": 21,
        "spam_revision": 5,
        "ham_revision": 2,
    }


def test_learn_stats_reports_unreachable_rspamd(client: TestClient) -> None:
    token = bootstrap(client)["token"]

    # No controller override: the app builds a real client against a
    # closed port, which must surface as 502, not an internal error.
    response = client.get(LEARN, headers=auth_headers(token))
    assert response.status_code == 502
    assert "unreachable" in response.json()["detail"]


def test_learn_stats_requires_authentication(client: TestClient) -> None:
    assert client.get(LEARN).status_code == 401
