"""Statistics endpoint tests."""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import Domain, Message
from mailguardian.utils import utcnow
from tests.test_auth import PASSWORD, auth_headers, bootstrap, login

API = "/api/v1/stats"

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

YESTERDAY = timedelta(hours=25)  # always lands on the previous calendar day


def seed_messages(run_db: Callable[[SessionFn], Any]) -> None:
    """Two domains; five messages: three today, two yesterday."""

    async def seed(session: AsyncSession) -> None:
        example = Domain(name="example.org")
        other = Domain(name="other.example")
        session.add(example)
        session.add(other)
        await session.flush()

        session.add(Message(domain_id=example.id, verdict="deliver"))
        session.add(Message(domain_id=example.id, verdict="quarantine"))
        session.add(Message(domain_id=None, verdict=None))  # not scanned yet
        session.add(
            Message(
                domain_id=example.id,
                verdict="reject",
                created_at=utcnow() - YESTERDAY,
            )
        )
        session.add(
            Message(
                domain_id=other.id,
                verdict="deliver",
                allow_listed=True,
                created_at=utcnow() - YESTERDAY,
            )
        )

    run_db(seed)


def test_summary_counts(client: TestClient, run_db: Callable[[SessionFn], Any]) -> None:
    token = bootstrap(client)["token"]
    seed_messages(run_db)

    body = client.get(f"{API}/summary", headers=auth_headers(token)).json()
    assert body["messages_total"] == 5
    assert body["messages_today"] == 3
    assert body["quarantined_total"] == 1
    assert body["quarantined_today"] == 1
    assert body["allow_listed_total"] == 1
    assert body["block_listed_total"] == 0
    assert body["users_total"] == 1
    assert body["domains_total"] == 2
    assert body["nodes_total"] == 0


def test_volumes_buckets_by_day(client: TestClient, run_db: Callable[[SessionFn], Any]) -> None:
    token = bootstrap(client)["token"]
    seed_messages(run_db)

    points = client.get(f"{API}/volumes?days=7", headers=auth_headers(token)).json()
    assert len(points) == 7
    assert [p["date"] for p in points] == sorted(p["date"] for p in points)

    today = points[-1]
    assert today["total"] == 3
    assert today["deliver"] == 1
    assert today["quarantine"] == 1
    assert today["other"] == 1

    yesterday = points[-2]
    assert yesterday["total"] == 2
    assert yesterday["reject"] == 1
    assert yesterday["deliver"] == 1

    # earlier days are zero-filled
    assert all(p["total"] == 0 for p in points[:-2])


def test_verdict_breakdown(client: TestClient, run_db: Callable[[SessionFn], Any]) -> None:
    token = bootstrap(client)["token"]
    seed_messages(run_db)

    breakdown = {
        entry["verdict"]: entry["count"]
        for entry in client.get(f"{API}/verdicts?days=7", headers=auth_headers(token)).json()
    }
    assert breakdown == {"deliver": 2, "quarantine": 1, "reject": 1, None: 1}


def test_domain_stats_include_zero_message_domains(
    client: TestClient, run_db: Callable[[SessionFn], Any]
) -> None:
    token = bootstrap(client)["token"]

    async def seed(session: AsyncSession) -> None:
        quiet = Domain(name="quiet.example")
        example = Domain(name="example.org")
        session.add(quiet)
        session.add(example)
        await session.flush()
        session.add(Message(domain_id=example.id, verdict="deliver"))
        session.add(Message(domain_id=example.id, verdict="quarantine"))

    run_db(seed)

    stats = client.get(f"{API}/domains", headers=auth_headers(token)).json()
    assert [
        {"domain_name": s["domain_name"], "total": s["total"], "quarantined": s["quarantined"]}
        for s in stats
    ] == [
        {"domain_name": "example.org", "total": 2, "quarantined": 1},
        {"domain_name": "quiet.example", "total": 0, "quarantined": 0},
    ]


def test_days_parameter_validated(client: TestClient) -> None:
    token = bootstrap(client)["token"]
    assert client.get(f"{API}/volumes?days=0", headers=auth_headers(token)).status_code == 422
    assert client.get(f"{API}/volumes?days=91", headers=auth_headers(token)).status_code == 422


def test_non_admin_forbidden(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    client.post(
        "/api/v1/users",
        json={"email": "alice@example.org", "password": PASSWORD},
        headers=auth_headers(admin_token),
    )
    user_token = login(client, "alice@example.org").json()["token"]

    assert client.get(f"{API}/summary", headers=auth_headers(user_token)).status_code == 403
