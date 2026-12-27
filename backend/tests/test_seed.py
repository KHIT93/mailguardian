"""Demo seeder tests: the awkward cases must actually be awkward."""

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import (
    Domain,
    Message,
    MessageReceivedHop,
    MessageScanReport,
    User,
)
from mailguardian.services import ingestion, seed

SessionFn = Callable[[AsyncSession], Awaitable[Any]]


def test_seed_demo_data_covers_the_awkward_cases(
    tmp_path: Path, run_db: Callable[[SessionFn], Any]
) -> None:
    settings = Settings(
        _env_file=None, message_store_dir=str(tmp_path / "store")
    )

    async def run(session: AsyncSession) -> dict[str, Any]:
        summary = await seed.seed_demo_data(session, settings, messages=120)
        messages = (await session.exec(select(Message))).all()
        domains = (await session.exec(select(Domain))).all()
        users = (await session.exec(select(User))).all()
        reports = (await session.exec(select(MessageScanReport))).all()
        hops = (await session.exec(select(MessageReceivedHop))).all()
        empty_sender = [m for m in messages if m.sender is None]
        long_subjects = [m for m in messages if m.subject and len(m.subject) > 200]
        released = [m for m in messages if m.released_at is not None]
        quarantined = [m for m in messages if m.verdict == "quarantine"]
        learned = [m for m in messages if m.learned is not None]
        stored = [m for m in messages if m.stored_path]
        allow_marked = [m for m in messages if m.allow_listed]
        block_marked = [m for m in messages if m.block_listed]
        return {
            "summary": summary,
            "total": len(messages),
            "domains": {d.name for d in domains},
            "users": {u.email for u in users},
            "reports": len(reports),
            "hops": len(hops),
            "public_hops": sum(1 for h in hops if h.is_public),
            "internal_hops": sum(1 for h in hops if h.ip and not h.is_public),
            "ipv6_hops": sum(1 for h in hops if h.ip and ":" in h.ip),
            "malformed_hops": sum(
                1
                for h in hops
                if h.ip is None
                and h.from_host is None
                and h.by_host is None
                and h.timestamp is None
            ),
            "empty_sender": len(empty_sender),
            "long_subjects": len(long_subjects),
            "released": len(released),
            "quarantined": len(quarantined),
            # quarantine always stores, so preview works on every row
            "quarantined_all_stored": all(m.stored_path for m in quarantined),
            "learned": len(learned),
            "stored": len(stored),
            "stored_files": all(
                ingestion.store_file_path(settings, m.stored_path).is_file()
                for m in stored
            ),
            "allow_marked": len(allow_marked),
            "block_marked": len(block_marked),
        }

    result = run_db(run)

    assert result["summary"].messages == 120
    assert result["total"] == 120
    assert result["domains"] == {"demo.example", "partner.example"}
    assert "admin@demo.example" in result["users"]
    assert "dadmin@demo.example" in result["users"]
    # the awkward subset exists and its files are on disk
    assert result["empty_sender"] >= 1
    assert result["long_subjects"] >= 1
    assert result["released"] >= 1
    assert result["quarantined"] >= 3
    assert result["quarantined_all_stored"]
    assert result["learned"] >= 2
    assert result["stored"] >= 9
    assert result["stored_files"]
    assert result["allow_marked"] >= 1
    assert result["block_marked"] >= 1
    # the bulk carries symbols for the reports views
    assert result["reports"] > 10
    # the seeded Received chains cover the relay-path awkward corpus
    assert result["hops"] >= 15
    assert result["public_hops"] >= 10
    assert result["internal_hops"] >= 2
    assert result["ipv6_hops"] >= 2
    assert result["malformed_hops"] >= 1
