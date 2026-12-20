"""Ingestion service tests: policy, registration, storage."""

from collections.abc import Awaitable, Callable
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import Domain, ListEntry, Message, MessageHeader
from mailguardian.services import ingestion
from mailguardian.services.rspamd import RspamdCheckResult, RspamdSymbol

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

RAW = (
    b"From: spammer@example.net\r\n"
    b"Subject: Totally legitimate offer\r\n"
    b"\r\n"
    b"Buy now!\r\n"
)

HEADERS = [
    ("From", "spammer@example.net"),
    ("Subject", "Totally legitimate offer"),
]


def check_result(action: str = "quarantine") -> RspamdCheckResult:
    return RspamdCheckResult(
        action=action,
        score=9.2,
        required_score=15.0,
        symbols={
            "BAYES_SPAM": RspamdSymbol(name="Bayes spam", score=3.0, description="Learned as spam"),
            "RBL_SPAMHAUS": RspamdSymbol(name="Spamhaus", score=2.0, options=["203.0.113.7"]),
        },
    )


def test_policy_allow_and_block(run_db: Callable[[SessionFn], Any]) -> None:
    async def seed(session: AsyncSession) -> None:
        session.add(ListEntry(kind="block", entry_type="sender", value="bad@example.net"))
        session.add(ListEntry(kind="allow", entry_type="domain", value="friend.example"))

    run_db(seed)

    async def check_allowed(session: AsyncSession) -> tuple[bool, bool]:
        allowed = await ingestion.evaluate_policy(
            session, sender="someone@friend.example", client_ip=None, client_hostname=None, domain_id=None
        )
        blocked = await ingestion.evaluate_policy(
            session, sender="bad@example.net", client_ip=None, client_hostname=None, domain_id=None
        )
        clean = await ingestion.evaluate_policy(
            session, sender="unknown@example.org", client_ip=None, client_hostname=None, domain_id=None
        )
        return allowed.allow_listed, blocked.block_listed, clean == ingestion.PolicyDecision()

    run_db(check_allowed)  # type: ignore[arg-type]


def test_policy_block_beats_allow(run_db: Callable[[SessionFn], Any]) -> None:
    async def seed(session: AsyncSession) -> None:
        session.add(ListEntry(kind="allow", entry_type="domain", value="example.net"))
        session.add(ListEntry(kind="block", entry_type="host", value="203.0.113.7"))

    run_db(seed)

    async def check(session: AsyncSession) -> ingestion.PolicyDecision:
        return await ingestion.evaluate_policy(
            session,
            sender="someone@example.net",
            client_ip="203.0.113.7",
            client_hostname=None,
            domain_id=None,
        )

    decision = run_db(check)
    assert decision.block_listed is True
    assert decision.allow_listed is False


def test_register_message_full_flow(
    tmp_path: Any, run_db: Callable[[SessionFn], Any]
) -> None:
    settings = Settings(_env_file=None, message_store_dir=str(tmp_path / "store"))

    async def seed(session: AsyncSession) -> None:
        session.add(Domain(name="example.org"))

    run_db(seed)

    async def register(session: AsyncSession) -> dict[str, Any]:
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender="<spammer@example.net>",
            recipients=["<victim@example.org>"],
            client_ip="203.0.113.7",
            client_hostname="mail.example.net",
            headers=HEADERS,
            raw=RAW,
            result=check_result(),
            policy=ingestion.PolicyDecision(),
            queue_id="3F2A1B9C4D5E",
        )
        headers_rows = (
            await session.exec(
                select(MessageHeader).where(MessageHeader.message_id == message.id)
            )
        ).all()
        return {
            "id": message.id,
            "stored": message.stored_path,
            "headers": len(headers_rows),
        }

    result = run_db(register)
    assert result["stored"] is not None
    assert result["headers"] == 2

    stored_file = tmp_path / "store" / result["stored"]
    assert stored_file.read_bytes() == RAW

    async def verify(session: AsyncSession) -> dict[str, Any]:
        message = await session.get(Message, result["id"])
        assert message is not None
        return {
            "verdict": message.verdict,
            "score": message.score,
            "scanned": message.scanned,
            "sender": message.sender,
            "domain_id": message.domain_id,
            "subject": message.subject,
            "queue": message.postfix_queue_id,
            "recipients": message.recipients,
        }

    state = run_db(verify)
    assert state["verdict"] == "quarantine"
    assert state["score"] == 9.2
    assert state["scanned"] is True
    assert state["sender"] == "spammer@example.net"
    assert state["domain_id"] == 1
    assert state["subject"] == "Totally legitimate offer"
    assert state["queue"] == "3F2A1B9C4D5E"
    assert state["recipients"] == ["victim@example.org"]


def test_policy_overrides_rspamd_verdict(
    tmp_path: Any, run_db: Callable[[SessionFn], Any]
) -> None:
    settings = Settings(_env_file=None, message_store_dir=str(tmp_path / "store"))

    async def seed(session: AsyncSession) -> None:
        session.add(ListEntry(kind="allow", entry_type="sender", value="friend@example.net"))

    run_db(seed)

    async def register(session: AsyncSession) -> dict[str, Any]:
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender="friend@example.net",
            recipients=["victim@example.org"],
            client_ip=None,
            client_hostname=None,
            headers=HEADERS,
            raw=RAW,
            result=check_result("reject"),  # would reject without the allow list
            policy=await ingestion.evaluate_policy(
                session,
                sender="friend@example.net",
                client_ip=None,
                client_hostname=None,
                domain_id=None,
            ),
            queue_id=None,
        )
        return {
            "verdict": message.verdict,
            "allow_listed": message.allow_listed,
            "scanned": message.scanned,
            "stored": message.stored_path,
        }

    state = run_db(register)
    assert state["verdict"] == "deliver"
    assert state["allow_listed"] is True
    assert state["scanned"] is True
    assert state["stored"] is not None  # store_messages defaults to True
