"""Scheduler tests: registry, runner, admin API."""

from collections.abc import Awaitable, Callable
from datetime import UTC, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import SchedulerTask, UserSession
from mailguardian.scheduler import register, run_due_tasks
from mailguardian.security import hash_token, new_session_token
from mailguardian.utils import utcnow
from tests.test_auth import auth_headers, bootstrap, login

API = "/api/v1/scheduler"

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

CALLS: list[dict[str, Any]] = []


@register("tests.echo")
async def echo_handler(_session: AsyncSession, payload: dict[str, Any]) -> None:
    """Record invocations for test assertions."""
    CALLS.append(payload)


def test_create_list_and_toggle_tasks(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)

    created = client.post(
        API,
        json={"name": "sessions.cleanup", "interval_seconds": 300},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "sessions.cleanup"
    assert body["enabled"] is True
    assert body["last_status"] is None

    unknown = client.post(
        API, json={"name": "does.not.exist", "interval_seconds": 300}, headers=headers
    )
    assert unknown.status_code == 422

    duplicate = client.post(
        API,
        json={"name": "sessions.cleanup", "interval_seconds": 300},
        headers=headers,
    )
    assert duplicate.status_code == 409

    listed = client.get(API, headers=headers).json()
    assert [t["name"] for t in listed] == ["sessions.cleanup"]

    toggled = client.patch(f"{API}/{body['uuid']}", json={"enabled": False}, headers=headers)
    assert toggled.status_code == 200
    assert toggled.json()["enabled"] is False


def test_trigger_marks_task_due(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)
    task = client.post(
        API, json={"name": "sessions.cleanup", "interval_seconds": 300}, headers=headers
    ).json()

    response = client.post(f"{API}/{task['uuid']}/run", headers=headers)
    assert response.status_code == 202


def test_log_ingest_offset_can_be_reset_and_is_audited(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)
    task = client.post(
        API,
        json={
            "name": "postfix.log_ingest",
            "interval_seconds": 300,
            "payload": {"offset": 4096},
        },
        headers=headers,
    ).json()

    updated = client.put(
        f"{API}/{task['uuid']}/offset", json={"offset": 128}, headers=headers
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["payload"]["offset"] == 128

    audit = client.get(
        "/api/v1/audit-log",
        params={"action": "scheduler.offset_updated"},
        headers=headers,
    ).json()
    assert len(audit) == 1
    assert audit[0]["detail"] == {
        "name": "postfix.log_ingest",
        "from": 4096,
        "to": 128,
    }
    assert audit[0]["target_id"] == task["uuid"]


def test_offset_rejects_non_ingest_tasks_and_negative_values(
    client: TestClient,
) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)
    cleanup = client.post(
        API, json={"name": "sessions.cleanup", "interval_seconds": 300}, headers=headers
    ).json()

    not_ingest = client.put(
        f"{API}/{cleanup['uuid']}/offset", json={"offset": 10}, headers=headers
    )
    assert not_ingest.status_code == 422

    ingest = client.post(
        API,
        json={"name": "rspamd.log_ingest", "interval_seconds": 300},
        headers=headers,
    ).json()
    negative = client.put(
        f"{API}/{ingest['uuid']}/offset", json={"offset": -1}, headers=headers
    )
    assert negative.status_code == 422


def test_run_due_tasks_executes_handler_with_payload(
    run_db: Callable[[SessionFn], Any]
) -> None:
    CALLS.clear()

    async def seed(session: AsyncSession) -> None:
        session.add(
            SchedulerTask(
                name="tests.echo",
                interval_seconds=3600,
                payload={"marker": "hello"},
                next_run_at=utcnow() - timedelta(seconds=1),
            )
        )

    run_db(seed)

    async def run(session: AsyncSession) -> int:
        return await run_due_tasks(session)

    assert run_db(run) == 1
    assert CALLS == [{"marker": "hello"}]

    async def check(session: AsyncSession) -> dict[str, Any]:
        task = (await session.exec(select(SchedulerTask))).first()
        assert task is not None
        next_run_at = task.next_run_at.replace(tzinfo=UTC) if task.next_run_at.tzinfo is None else task.next_run_at
        return {"last_status": task.last_status, "next": next_run_at > utcnow()}

    state = run_db(check)
    assert state["last_status"] == "ok"
    assert state["next"] is True


def test_run_due_tasks_records_unknown_handler_error(
    run_db: Callable[[SessionFn], Any]
) -> None:
    async def seed(session: AsyncSession) -> None:
        session.add(
            SchedulerTask(
                name="no.such.handler",
                interval_seconds=3600,
                next_run_at=utcnow() - timedelta(seconds=1),
            )
        )

    run_db(seed)

    async def run(session: AsyncSession) -> int:
        return await run_due_tasks(session)

    assert run_db(run) == 1

    async def check(session: AsyncSession) -> str | None:
        task = (await session.exec(select(SchedulerTask))).first()
        assert task is not None
        return task.last_status

    assert run_db(check) == "error"


def test_sessions_cleanup_purges_expired_sessions(
    client: TestClient, run_db: Callable[[SessionFn], Any]
) -> None:
    bootstrap(client)
    live_token = login(client).json()["token"]

    async def seed(session: AsyncSession) -> None:
        session.add(
            SchedulerTask(
                name="sessions.cleanup",
                interval_seconds=3600,
                next_run_at=utcnow() - timedelta(seconds=1),
            )
        )
        session.add(
            UserSession(
                user_id=1,
                token_hash=hash_token(new_session_token()),
                expires_at=utcnow() - timedelta(hours=1),
            )
        )

    run_db(seed)

    async def run(session: AsyncSession) -> int:
        return await run_due_tasks(session)

    assert run_db(run) == 1

    async def count(session: AsyncSession) -> tuple[int, int]:
        sessions = (await session.exec(select(UserSession))).all()
        return len(sessions), sum(1 for s in sessions if s.token_hash == hash_token(live_token))

    total, live = run_db(count)
    # bootstrap and login each hold a live session; only the expired one is gone
    assert total == 2
    assert live == 1
