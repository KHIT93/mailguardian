"""Statistics endpoint tests."""

import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import select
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


def _make_domain_user(
    client: TestClient,
    admin_token: str,
    *,
    email: str,
    domain_uuid: str,
    is_domain_admin: bool,
) -> str:
    """Create a user, attach them to a domain, return their token."""
    created = client.post(
        "/api/v1/users",
        json={"email": email, "password": PASSWORD},
        headers=auth_headers(admin_token),
    ).json()
    response = client.post(
        f"/api/v1/domains/{domain_uuid}/members",
        json={"user_uuid": created["uuid"], "is_admin": is_domain_admin},
        headers=auth_headers(admin_token),
    )
    assert response.status_code == 201, response.text
    return login(client, email).json()["token"]


def test_reports_scoped_to_domain_admins(
    client: TestClient, run_db: Callable[[SessionFn], Any]
) -> None:
    """Reports follow domain administration: admins see their domains,
    plain members and outsiders get nothing."""
    admin_token = bootstrap(client)["token"]
    seed_messages(run_db)

    async def find_domain(session: AsyncSession) -> dict[str, str]:
        example = (
            await session.exec(select(Domain).where(Domain.name == "example.org"))
        ).first()
        other = (
            await session.exec(select(Domain).where(Domain.name == "other.example"))
        ).first()
        assert example is not None and other is not None
        return {"example": str(example.uuid), "other": str(other.uuid)}

    uuids = run_db(find_domain)

    dadmin_token = _make_domain_user(
        client,
        admin_token,
        email="dadmin@example.org",
        domain_uuid=uuids["example"],
        is_domain_admin=True,
    )
    member_token = _make_domain_user(
        client,
        admin_token,
        email="member@example.org",
        domain_uuid=uuids["example"],
        is_domain_admin=False,
    )

    # a plain member gets no Reports at all
    member_headers = auth_headers(member_token)
    assert client.get(f"{API}/volumes", headers=member_headers).status_code == 403
    assert client.get(f"{API}/verdicts", headers=member_headers).status_code == 403
    assert client.get(f"{API}/domains", headers=member_headers).status_code == 403
    assert client.get(f"{API}/symbols", headers=member_headers).status_code == 403

    # the domain administrator sees only their domain's mail
    dadmin_headers = auth_headers(dadmin_token)
    volumes = client.get(f"{API}/volumes?days=7", headers=dadmin_headers).json()
    # example.org owns three of the five; the domain-less one is invisible
    assert sum(p["total"] for p in volumes) == 3

    breakdown = {
        entry["verdict"]: entry["count"]
        for entry in client.get(f"{API}/verdicts?days=7", headers=dadmin_headers).json()
    }
    assert breakdown == {"deliver": 1, "quarantine": 1, "reject": 1}

    domains = client.get(f"{API}/domains?days=7", headers=dadmin_headers).json()
    assert [d["domain_name"] for d in domains] == ["example.org"]
    assert domains[0]["total"] == 3

    symbols = client.get(
        f"{API}/symbols?days=7&domain_uuid={uuids['example']}", headers=dadmin_headers
    )
    assert symbols.status_code == 200

    # a domain they do not administrate reads as missing
    foreign = client.get(
        f"{API}/symbols?days=7&domain_uuid={uuids['other']}", headers=dadmin_headers
    )
    assert foreign.status_code == 404


def test_reports_forbidden_without_membership(client: TestClient) -> None:
    admin_token = bootstrap(client)["token"]
    client.post(
        "/api/v1/users",
        json={"email": "lonely@example.org", "password": PASSWORD},
        headers=auth_headers(admin_token),
    )
    user_token = login(client, "lonely@example.org").json()["token"]

    assert client.get(f"{API}/volumes", headers=auth_headers(user_token)).status_code == 403
    # the admin-only dashboard endpoints stay admin-only
    assert client.get(f"{API}/summary", headers=auth_headers(user_token)).status_code == 403
    assert client.get(f"{API}/hourly", headers=auth_headers(user_token)).status_code == 403


def seed_scan_reports(run_db: SessionFn) -> dict[str, Any]:
    """Three messages with symbol results; BAYES_SPAM hits twice."""

    async def seed(session: AsyncSession) -> dict[str, Any]:
        from mailguardian.models import MessageScanReport

        first = Message(verdict="quarantine")
        second = Message(verdict="quarantine")
        third = Message(verdict="deliver")
        session.add(first)
        session.add(second)
        session.add(third)
        await session.flush()
        session.add(
            MessageScanReport(message_id=first.id, symbol="BAYES_SPAM", score=3.5)
        )
        session.add(
            MessageScanReport(message_id=first.id, symbol="RBL_SPAMHAUS", score=2.0)
        )
        session.add(
            MessageScanReport(message_id=second.id, symbol="BAYES_SPAM", score=4.0)
        )
        return {"first": str(first.uuid)}

    return run_db(seed)


def test_symbol_breakdown_counts_and_scores(client: TestClient, run_db: SessionFn) -> None:
    token = bootstrap(client)["token"]
    seed_scan_reports(run_db)

    breakdown = client.get(
        f"{API}/symbols?days=7", headers=auth_headers(token)
    ).json()
    # most-matched symbol first, then alphabetical for ties
    assert breakdown[0] == {"symbol": "BAYES_SPAM", "count": 2, "total_score": 7.5}
    assert breakdown[1] == {"symbol": "RBL_SPAMHAUS", "count": 1, "total_score": 2.0}

    limited = client.get(
        f"{API}/symbols?limit=1", headers=auth_headers(token)
    ).json()
    assert len(limited) == 1


def test_symbol_breakdown_filters_by_domain(client: TestClient, run_db: SessionFn) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)

    async def seed(session: AsyncSession) -> dict[str, Any]:
        from mailguardian.models import MessageScanReport

        domain = Domain(name="example.org")
        session.add(domain)
        await session.flush()
        inside = Message(domain_id=domain.id, verdict="quarantine")
        outside = Message(verdict="quarantine")
        session.add(inside)
        session.add(outside)
        await session.flush()
        session.add(
            MessageScanReport(message_id=inside.id, symbol="BAYES_SPAM", score=3.0)
        )
        session.add(
            MessageScanReport(message_id=outside.id, symbol="RBL_SPAMHAUS", score=9.0)
        )
        return {"domain_uuid": str(domain.uuid)}

    seeded = run_db(seed)

    breakdown = client.get(
        f"{API}/symbols?domain_uuid={seeded['domain_uuid']}",
        headers=headers,
    ).json()
    assert breakdown == [
        {"symbol": "BAYES_SPAM", "count": 1, "total_score": 3.0}
    ]

    missing = client.get(
        f"{API}/symbols?domain_uuid={uuid.uuid4()}", headers=headers
    )
    assert missing.status_code == 404
