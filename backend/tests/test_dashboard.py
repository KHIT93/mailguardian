"""Dashboard tests: system probes, the Postfix queue, hourly stats."""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel.ext.asyncio.session import AsyncSession

import mailguardian.api.v1.dashboard as dashboard_module
from mailguardian.api.deps import get_rspamd_controller_client
from mailguardian.models import Message
from mailguardian.services.system import CommandResult
from mailguardian.utils import utcnow
from tests.test_auth import auth_headers, bootstrap

API = "/api/v1/dashboard"

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

POSTQUEUE_OUTPUT = "\n".join(
    [
        '{"queue_name":"deferred","queue_id":"3F2A1B9C4D5E","arrival_time":1766000000.5,'
        '"message_size":2048,"sender":"spammer@example.net",'
        '"recipients":[{"address":"victim@example.org","delay_reason":"connection refused"}]}',
        '{"queue_name":"hold","queue_id":"9Z8Y7X!","arrival_time":1766000100.0,'
        '"message_size":128,"sender":"bounce@example.org",'
        '"recipients":[{"address":"gone@example.net","delay_reason":"host not found"}]}',
    ]
)


class DashboardController:
    """Stand-in Rspamd controller: up, with a version."""

    async def ping(self) -> bool:
        return True

    async def stat(self) -> Any:
        from mailguardian.services.rspamd import RspamdStat

        return RspamdStat(version="3.10.0")

    async def aclose(self) -> None:
        pass


@pytest.fixture
def host_commands(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[list[str]]]:
    """Stub the host-command seam; record every invocation."""
    calls: dict[str, list[list[str]]] = {}

    async def fake_run_command(
        args: list[str], *, _timeout: float = 5.0
    ) -> CommandResult | None:
        calls.setdefault(" ".join(args[:2]), []).append(args)
        if args[0].endswith("postqueue"):
            return CommandResult(code=0, output=POSTQUEUE_OUTPUT)
        if args[:2] == ["systemctl", "is-active"]:
            return CommandResult(code=0, output="active")
        if args[:2] == ["/usr/sbin/postconf", "-h"]:
            return CommandResult(code=0, output="3.10.4")
        if args[:1] == ["clamscan"]:
            return CommandResult(code=0, output="ClamAV 1.4.2/27310/Mon Dec 21 06:23:11 2026")
        if args[0].endswith("postsuper"):
            return CommandResult(code=0, output="3F2A1B9C4D5E: removed")
        return CommandResult(code=0, output="")

    monkeypatch.setattr(dashboard_module.system, "run_command", fake_run_command)
    return calls


def test_system_status_reports_services_and_load(
    client: TestClient, host_commands: dict[str, list[list[str]]]
) -> None:
    bootstrap(client)
    client.app.dependency_overrides[get_rspamd_controller_client] = (
        lambda: DashboardController()
    )
    token = login_token(client)

    body = client.get(f"{API}/system", headers=auth_headers(token)).json()
    by_name = {s["name"]: s for s in body["services"]}
    assert by_name["backend"]["up"] is True
    assert by_name["rspamd"] == {
        "name": "rspamd",
        "up": True,
        "version": "3.10.0",
        "detail": None,
    }
    assert by_name["postfix"]["up"] is True
    assert by_name["postfix"]["version"] == "3.10.4"
    assert by_name["redis"]["up"] is True
    assert by_name["clamav"]["up"] is True
    assert set(body["load"]) == {"1", "5", "15"}
    # the Postfix probe really went through the host-command seam
    assert "systemctl is-active" in host_commands
    assert "/usr/sbin/postconf -h" in host_commands


def login_token(client: TestClient) -> str:
    from tests.test_auth import login

    return login(client).json()["token"]


def test_queue_lists_postqueue_json(
    client: TestClient, host_commands: dict[str, list[list[str]]]
) -> None:
    token = bootstrap(client)["token"]

    page = client.get(f"{API}/queue", headers=auth_headers(token)).json()
    assert page["available"] is True
    assert "/usr/sbin/postqueue -j" in host_commands
    assert len(page["items"]) == 2
    first = page["items"][0]
    assert first["queue_id"] == "3F2A1B9C4D5E"
    assert first["queue_name"] == "deferred"
    assert first["message_size"] == 2048
    assert first["recipients"][0]["delay_reason"] == "connection refused"


def test_queue_actions_run_postsuper_and_are_audited(
    client: TestClient, host_commands: dict[str, list[list[str]]]
) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)

    response = client.post(
        f"{API}/queue/3F2A1B9C4D5E/delete", headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "queue_id": "3F2A1B9C4D5E",
        "action": "delete",
        "output": "3F2A1B9C4D5E: removed",
    }
    # postsuper ran with the delete flag, exec'd (never a shell)
    assert host_commands["/usr/sbin/postsuper -d"][0] == [
        "/usr/sbin/postsuper",
        "-d",
        "3F2A1B9C4D5E",
    ]

    log = client.get("/api/v1/audit-log?action=queue.delete", headers=headers).json()
    assert [e["target_id"] for e in log] == ["3F2A1B9C4D5E"]

    unknown = client.post(f"{API}/queue/3F2A1B9C4D5E/purge", headers=headers)
    assert unknown.status_code == 422
    bad_id = client.post(f"{API}/queue/bad;id/delete", headers=headers)
    assert bad_id.status_code == 422


def test_hourly_stats_bucket_by_hour(
    client: TestClient, run_db: SessionFn
) -> None:
    """Messages processed per hour land in their own buckets."""
    token = bootstrap(client)["token"]

    async def seed(session: AsyncSession) -> None:
        now = utcnow()
        session.add(Message(sender="a@example.net", recipients=[], received_at=now))
        session.add(Message(sender="b@example.net", recipients=[], received_at=now))
        session.add(
            Message(
                sender="c@example.net",
                recipients=[],
                received_at=now - timedelta(hours=3),
            )
        )

    run_db(seed)

    points = client.get(
        "/api/v1/stats/hourly?hours=24", headers=auth_headers(token)
    ).json()
    assert len(points) == 24
    this_hour = points[-1]
    three_hours_ago = points[-4]
    assert this_hour["total"] == 2
    assert three_hours_ago["total"] == 1
    assert sum(p["total"] for p in points[:-4]) == 0
