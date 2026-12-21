"""Ingestion service tests: registration, storage, list marks."""

from collections.abc import Awaitable, Callable
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import Domain, Message, MessageHeader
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


def test_list_marks_follow_symbols_not_db_lookups(
    tmp_path: Any, run_db: Callable[[SessionFn], Any]
) -> None:
    """Rspamd owns the Verdict; the marks come from its multimap symbols.

    A DB allow entry alone does not bend the Verdict — Rspamd's own
    maps enforce it, and the evidence rides back in the scan result.
    """
    settings = Settings(_env_file=None, message_store_dir=str(tmp_path / "store"))

    async def seed(session: AsyncSession) -> None:
        from mailguardian.models import ListEntry

        session.add(ListEntry(kind="allow", entry_type="sender", value="friend@example.net"))

    run_db(seed)

    async def register(session: AsyncSession) -> dict[str, Any]:
        # Rspamd enforced the allow list: forced accept, symbol inserted.
        listed = RspamdCheckResult(
            action="no action",
            score=-1.2,
            required_score=15.0,
            symbols={
                "MG_ALLOW_SENDER": RspamdSymbol(
                    name="MailGuardian allow list", score=0.0
                ),
                "BAYES_HAM": RspamdSymbol(name="Bayes ham", score=-1.2),
            },
        )
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender="friend@example.net",
            recipients=["victim@example.org"],
            client_ip=None,
            client_hostname=None,
            headers=HEADERS,
            raw=RAW,
            result=listed,
            queue_id=None,
        )
        return {
            "verdict": message.verdict,
            "allow_listed": message.allow_listed,
            "block_listed": message.block_listed,
            "scanned": message.scanned,
            "stored": message.stored_path,
        }

    state = run_db(register)
    assert state["verdict"] == "deliver"
    assert state["allow_listed"] is True
    assert state["block_listed"] is False
    assert state["scanned"] is True
    assert state["stored"] is not None  # store_messages defaults to True


def test_blocked_symbol_marks_and_verdict_stand(
    tmp_path: Any, run_db: Callable[[SessionFn], Any]
) -> None:
    settings = Settings(_env_file=None, message_store_dir=str(tmp_path / "store"))

    async def register(session: AsyncSession) -> dict[str, Any]:
        blocked = RspamdCheckResult(
            action="reject",
            score=0.0,
            required_score=15.0,
            symbols={
                "MG_BLOCK_SENDER": RspamdSymbol(
                    name="MailGuardian block list", score=0.0
                ),
            },
        )
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender="bad@example.net",
            recipients=["victim@example.org"],
            client_ip=None,
            client_hostname=None,
            headers=HEADERS,
            raw=RAW,
            result=blocked,
            queue_id=None,
        )
        return {
            "verdict": message.verdict,
            "allow_listed": message.allow_listed,
            "block_listed": message.block_listed,
        }

    state = run_db(register)
    assert state["verdict"] == "reject"
    assert state["block_listed"] is True
    assert state["allow_listed"] is False
