"""Live policy maps: DB rows → Redis hashes and settings blobs."""

import json
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import Domain, ListEntry, SchedulerTask
from mailguardian.runtime import CoreContainer
from mailguardian.scheduler import run_due_tasks
from mailguardian.services import policy
from mailguardian.services.rspamd import RspamdCheckResult, RspamdSymbol
from mailguardian.utils import utcnow
from tests.conftest import FakeRedis
from tests.test_auth import auth_headers, bootstrap

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

LISTS = "/api/v1/list-entries"
DOMAINS = "/api/v1/domains"


def symbol(name: str) -> RspamdSymbol:
    return RspamdSymbol(name=name, score=0.0)


def test_flags_follow_multimap_symbols() -> None:
    """The allow/block marks come from Rspamd's multimap symbols."""
    blocked = RspamdCheckResult(
        action="reject",
        symbols={"MG_BLOCK_SENDER": symbol("x"), "RBL_SPAMHAUS": symbol("y")},
    )
    assert policy.flags_from_result(blocked) == (False, True)

    allowed = RspamdCheckResult(
        action="no action",
        symbols={"MG_ALLOW_IP": symbol("x"), "MG_ALLOW_HOST": symbol("y")},
    )
    assert policy.flags_from_result(allowed) == (True, False)

    unlisted = RspamdCheckResult(action="no action", symbols={"BAYES_HAM": symbol("x")})
    assert policy.flags_from_result(unlisted) == (False, False)
    assert policy.flags_from_result(None) == (False, False)


def test_collect_groups_entries_by_kind_type_and_scope(
    run_db: Callable[[SessionFn], Any]
) -> None:
    """Host values split into ip/hostname maps; scopes become hash suffixes."""

    async def seed(session: AsyncSession) -> None:
        session.add(Domain(name="example.org"))
        session.add(
            ListEntry(kind="allow", entry_type="sender", value="friend@example.net")
        )
        session.add(
            ListEntry(kind="block", entry_type="host", value="203.0.113.7")
        )
        session.add(
            ListEntry(kind="block", entry_type="host", value="mail.spammer.example")
        )
        session.add(
            ListEntry(kind="allow", entry_type="sender", value="pal@example.net", domain_id=1)
        )

    run_db(seed)

    async def collect(session: AsyncSession) -> dict[str, dict[str, str]]:
        return await policy.collect_policy_maps(session)

    assert run_db(collect) == {
        "mg:allow:sender": {"friend@example.net": "1"},
        "mg:block:ip": {"203.0.113.7": "1"},
        "mg:block:host": {"mail.spammer.example": "1"},
        "mg:allow:sender:example.org": {"pal@example.net": "1"},
    }


def test_sync_replaces_policy_hashes_and_keeps_foreign_keys(
    run_db: Callable[[SessionFn], Any]
) -> None:
    redis = FakeRedis()
    redis.hashes["mg:allow:sender"] = {"stale@example.net": "1"}
    redis.hashes["mg:block:sender:gone.example"] = {"old@example.net": "1"}
    redis.strings["mg:setting:domain:gone.example"] = "{}"
    redis.strings["mg:unrelated"] = "keep"

    async def seed(session: AsyncSession) -> None:
        session.add(
            ListEntry(kind="allow", entry_type="sender", value="fresh@example.net")
        )

    run_db(seed)

    async def sync(session: AsyncSession) -> dict[str, int]:
        return await policy.sync_policy(session, redis)

    summary = run_db(sync)
    assert summary == {"hashes": 1, "entries": 1, "settings": 0}
    assert redis.hashes["mg:allow:sender"] == {"fresh@example.net": "1"}
    assert "mg:block:sender:gone.example" not in redis.hashes
    assert "mg:setting:domain:gone.example" not in redis.strings
    # Keys outside the policy namespace are never touched.
    assert "mg:unrelated" in redis.strings


def test_domain_policy_renders_settings_blob(
    run_db: Callable[[SessionFn], Any]
) -> None:
    """A Domain Policy becomes a live settings blob keyed by domain."""
    from mailguardian.models import DomainPolicy

    async def seed(session: AsyncSession) -> None:
        session.add(Domain(name="example.org"))
        session.add(Domain(name="plain.example"))
        session.add(
            DomainPolicy(
                domain_id=1,
                reject_score=12.5,
                add_header_score=4.0,
                quarantine_score=None,
                greylist_score=None,
                symbol_scores={"BAYES_SPAM": 2.5},
            )
        )

    run_db(seed)

    async def collect(session: AsyncSession) -> dict[str, str]:
        return await policy.collect_domain_settings(session)

    blobs = run_db(collect)
    # Only domains with an effective policy render; "plain.example" has none.
    assert list(blobs) == ["mg:setting:domain:example.org"]
    assert json.loads(blobs["mg:setting:domain:example.org"]) == {
        "actions": {"reject": 12.5, "add header": 4.0},
        "symbols": {"BAYES_SPAM": 2.5},
    }


def test_sync_failure_is_best_effort(run_db: Callable[[SessionFn], Any]) -> None:
    class BrokenRedis:
        def scan_iter(self, match: str) -> Any:
            raise RuntimeError("redis is down")

    async def seed(session: AsyncSession) -> None:
        session.add(
            ListEntry(kind="block", entry_type="domain", value="spam.example")
        )

    run_db(seed)

    async def attempt(session: AsyncSession) -> bool:
        return await policy.best_effort_sync(session, BrokenRedis())  # type: ignore[arg-type]

    assert run_db(attempt) is False


def test_list_api_renders_maps_live(client: Any, fake_redis: FakeRedis) -> None:
    """Creating and deleting entries updates the Redis maps immediately."""
    token = bootstrap(client)["token"]
    headers = auth_headers(token)

    created = client.post(
        LISTS,
        json={"kind": "allow", "entry_type": "sender", "value": "friend@example.net"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assert fake_redis.hashes["mg:allow:sender"] == {"friend@example.net": "1"}

    # A domain-scoped entry lands in the per-domain hash.
    domain = client.post(
        DOMAINS, json={"name": "example.org"}, headers=headers
    ).json()
    client.post(
        LISTS,
        json={
            "kind": "block",
            "entry_type": "sender",
            "value": "bad@example.net",
            "domain_uuid": domain["uuid"],
        },
        headers=headers,
    )
    assert fake_redis.hashes["mg:block:sender:example.org"] == {"bad@example.net": "1"}

    # Deleting removes the entry from the maps.
    client.delete(f"{LISTS}/{created.json()['uuid']}", headers=headers)
    assert "mg:allow:sender" not in fake_redis.hashes


def test_policy_sync_task_self_heals(run_db: Callable[[SessionFn], Any]) -> None:
    """The scheduler job re-renders policy from the database."""
    redis = FakeRedis()
    redis.hashes["mg:allow:sender"] = {"stale@example.net": "1"}

    async def seed(session: AsyncSession) -> None:
        session.add(
            ListEntry(kind="allow", entry_type="sender", value="healed@example.net")
        )
        session.add(
            SchedulerTask(
                name="policy.sync",
                interval_seconds=3600,
                next_run_at=utcnow() - timedelta(seconds=1),
            )
        )

    run_db(seed)

    async def run(session: AsyncSession) -> int:
        await CoreContainer.redis_client.override(redis)
        try:
            return await run_due_tasks(session)
        finally:
            await CoreContainer.redis_client.reset_override()

    assert run_db(run) == 1
    assert redis.hashes["mg:allow:sender"] == {"healed@example.net": "1"}

    async def check(session: AsyncSession) -> dict[str, Any]:
        task = (
            await session.exec(select(SchedulerTask).where(SchedulerTask.name == "policy.sync"))
        ).first()
        assert task is not None
        return {"status": task.last_status, "payload": task.payload}

    state = run_db(check)
    assert state["status"] == "ok"
    assert state["payload"]["last_summary"] == {
        "hashes": 1,
        "entries": 1,
        "settings": 0,
    }
