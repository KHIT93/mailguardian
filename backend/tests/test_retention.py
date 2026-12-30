"""Quarantine retention and cleanup tests (#268).

Cleanup deletes expired unreleased quarantined messages — never
released or delivered ones — together with their child records and
stored files; the per-domain override wins over the global value; 0
keeps held mail forever; retention lives in the database, so a change
applies to the next run without a restart; one audit entry summarises
each run; and the message surfaces carry the countdown.
"""

import uuid as uuidlib
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import (
    AuditLog,
    Domain,
    DomainPolicy,
    Message,
    MessageHeader,
)
from mailguardian.services import retention
from mailguardian.utils import utcnow

RunDb = Callable[[Callable[[AsyncSession], Awaitable[Any]]], Any]

# A settings instance pointing the message store at a temp directory,
# so stored-file cleanup is observable.
STORE = Path("/tmp/opencode/mg-retention-test")


def make_settings(store: Path = STORE, **overrides: Any) -> Settings:
    values: dict[str, Any] = {"message_store_dir": str(store)}
    values.update(overrides)
    return Settings(_env_file=None, **values)


async def seed_domain(session: AsyncSession, name: str) -> Domain:
    domain = Domain(name=name)
    session.add(domain)
    await session.flush()
    return domain


async def seed_message(
    session: AsyncSession,
    *,
    domain_id: int | None,
    verdict: str,
    age_days: float,
    released: bool = False,
    stored_path: str | None = None,
) -> Message:
    message = Message(
        domain_id=domain_id,
        verdict=verdict,
        sender="someone@example.org",
        recipients=["victim@example.org"],
        subject="Test",
        size=1024,
        created_at=utcnow() - timedelta(days=age_days),
        received_at=utcnow() - timedelta(days=age_days),
        released_at=utcnow() if released else None,
        stored_path=stored_path,
    )
    session.add(message)
    await session.flush()
    session.add(MessageHeader(message_id=message.id, position=0, name="Subject", value="Test"))
    return message


def cleanup(run_db: RunDb, settings: Settings) -> dict[str, Any]:
    async def _run(session: AsyncSession) -> dict[str, Any]:
        return await retention.cleanup_expired(session, settings)

    return run_db(_run)


def messages(run_db: RunDb) -> list[Message]:
    async def _all(session: AsyncSession) -> list[Message]:
        return list((await session.exec(select(Message))).all())

    return run_db(_all)


def _write(store: Path, name: str) -> str:
    store.mkdir(parents=True, exist_ok=True)
    (store / name).write_bytes(b"raw eml")
    return name


def test_cleanup_deletes_only_expired_held_messages(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> list[Any]:
        domain = await seed_domain(session, "example.org")
        ids = []
        ids.append(
            (
                await seed_message(
                    session,
                    domain_id=domain.id,
                    verdict="quarantine",
                    age_days=10,
                    stored_path=_write(STORE, "expired.eml"),
                )
            ).uuid
        )
        ids.append(
            (await seed_message(session, domain_id=domain.id, verdict="quarantine", age_days=10, released=True)).uuid
        )
        ids.append(
            (await seed_message(session, domain_id=domain.id, verdict="deliver", age_days=10)).uuid
        )
        ids.append(
            (await seed_message(session, domain_id=domain.id, verdict="quarantine", age_days=1)).uuid
        )
        return ids

    expired_uuid, released_uuid, delivered_uuid, fresh_uuid = run_db(_seed)

    summary = cleanup(run_db, make_settings())
    assert summary["deleted"] == 1
    assert summary["bytes_freed"] == 1024
    assert summary["by_domain"] == {"example.org": 1}

    remaining = {message.uuid for message in messages(run_db)}
    # Expired held mail went; released, delivered and fresh stayed.
    assert remaining == {released_uuid, delivered_uuid, fresh_uuid}

    # Storage and database agree: the expired message's file is gone
    # and no orphaned children remain.
    assert not (STORE / "expired.eml").exists()

    async def _children(session: AsyncSession) -> int:
        return len((await session.exec(select(MessageHeader))).all())

    assert run_db(_children) == 3  # one per surviving message

    # One audit entry summarising the run.
    async def _audit(session: AsyncSession) -> list[dict[str, Any]]:
        rows = (
            await session.exec(select(AuditLog).where(AuditLog.action == "quarantine.cleanup"))
        ).all()
        return [row.detail for row in rows]

    assert run_db(_audit) == [
        {"deleted": 1, "bytes_freed": 1024, "by_domain": {"example.org": 1}}
    ]


def test_per_domain_override_and_keep_forever(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> None:
        strict = await seed_domain(session, "strict.example")
        relaxed = await seed_domain(session, "relaxed.example")
        forever = await seed_domain(session, "forever.example")
        session.add(
            DomainPolicy(domain_id=strict.id, quarantine_retention_days=1)
        )
        session.add(
            DomainPolicy(domain_id=forever.id, quarantine_retention_days=0)
        )
        for domain in (strict, relaxed, forever):
            await seed_message(
                session, domain_id=domain.id, verdict="quarantine", age_days=3
            )

    run_db(_seed)
    summary = cleanup(run_db, make_settings())
    # strict.example (1 day) lost its held mail; relaxed (global 7)
    # and forever (0) kept theirs.
    assert summary["by_domain"] == {"strict.example": 1}
    assert len(messages(run_db)) == 2


def test_retention_changes_apply_without_a_restart(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> None:
        domain = await seed_domain(session, "example.org")
        await seed_message(
            session, domain_id=domain.id, verdict="quarantine", age_days=3
        )

    run_db(_seed)
    settings = make_settings()

    # Three days held, seven days retention: nothing goes.
    assert cleanup(run_db, settings)["deleted"] == 0
    assert len(messages(run_db)) == 1

    # The operator tightens retention to two days — the live
    # configuration, no restart — and the next run takes the message.
    async def _tighten(session: AsyncSession) -> int:
        return await retention.set_global_retention_days(session, 2)

    assert run_db(_tighten) == 2
    assert cleanup(run_db, settings)["deleted"] == 1
    assert messages(run_db) == []


def test_message_expiry_in_the_api(client: TestClient, run_db: RunDb) -> None:
    from tests.test_auth import auth_headers, bootstrap

    async def _seed(session: AsyncSession) -> uuidlib.UUID:
        domain = await seed_domain(session, "example.org")
        held = await seed_message(
            session, domain_id=domain.id, verdict="quarantine", age_days=0
        )
        await seed_message(
            session, domain_id=domain.id, verdict="quarantine", age_days=0, released=True
        )
        return held.uuid

    held_uuid = run_db(_seed)
    token = bootstrap(client)["token"]

    listed = client.get(
        "/api/v1/messages", params={"verdict": "quarantine"}, headers=auth_headers(token)
    ).json()["items"]
    by_uuid = {item["uuid"]: item for item in listed}
    held = by_uuid[str(held_uuid)]
    assert held["expires_at"] is not None
    # Seven days from now (the safe default), give or take a minute.
    from datetime import datetime

    delta = datetime.fromisoformat(held["expires_at"]) - datetime.now(
        datetime.fromisoformat(held["expires_at"]).tzinfo
    )
    assert timedelta(days=6, hours=23) < delta <= timedelta(days=7)
    released = next(item for item in listed if item["uuid"] != str(held_uuid))
    assert released["expires_at"] is None

    detail = client.get(
        f"/api/v1/messages/{held_uuid}", headers=auth_headers(token)
    ).json()["message"]
    assert detail["expires_at"] == held["expires_at"]


def test_domain_policy_retention_round_trip(
    client: TestClient, run_db: RunDb
) -> None:
    from tests.test_auth import auth_headers, bootstrap

    async def _seed(session: AsyncSession) -> str:
        domain = await seed_domain(session, "policy.example")
        return str(domain.uuid)

    domain_uuid = run_db(_seed)
    token = bootstrap(client)["token"]

    put = client.put(
        f"/api/v1/domain-policies/{domain_uuid}",
        json={"quarantine_retention_days": 14},
        headers=auth_headers(token),
    )
    assert put.status_code == 200, put.text
    assert put.json()["quarantine_retention_days"] == 14

    # Omitted on a later upsert: inherits again (None).
    put_again = client.put(
        f"/api/v1/domain-policies/{domain_uuid}",
        json={"reject_score": 9.0},
        headers=auth_headers(token),
    )
    assert put_again.status_code == 200
    assert put_again.json()["quarantine_retention_days"] is None

    # Invalid values are rejected up front.
    bad = client.put(
        f"/api/v1/domain-policies/{domain_uuid}",
        json={"quarantine_retention_days": -1},
        headers=auth_headers(token),
    )
    assert bad.status_code == 422
