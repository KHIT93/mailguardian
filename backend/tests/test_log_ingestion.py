"""Log ingestion tests: parsers and scheduler jobs."""

import uuid as uuidlib
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import Message, MessageTransportEntry
from mailguardian.parsers.postfix import parse_postfix_line
from mailguardian.parsers.rspamd import parse_rspamd_line
from mailguardian.scheduler import postfix_log_ingest, rspamd_log_ingest

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

QID = "3F2A1B9C4D5E"

POSTFIX_LOG = "\n".join(
    [
        "Dec 20 21:10:04 mx1 postfix/smtpd[1234]: connect from mail.example.net[203.0.113.7]",
        f"Dec 20 21:10:05 mx1 postfix/cleanup[1235]: {QID}: message-id=<abc@example.net>",
        f"Dec 20 21:10:06 mx1 postfix/qmgr[1236]: {QID}: from=<sender@example.net>, size=1234, nrcpt=1 (queue active)",
        f"Dec 20 21:10:07 mx1 postfix/smtp[1237]: {QID}: to=<rcpt@example.org>, relay=mx.example.org[10.0.0.1]:25, delay=1.2, status=sent (250 Ok)",
        f"Dec 20 21:10:08 mx1 postfix/qmgr[1236]: {QID}: removed",
        "Dec 20 21:11:00 mx1 dovecot[999]: imap-login: Login user=victim",
    ]
) + "\n"


def test_parse_postfix_lines() -> None:
    lines = POSTFIX_LOG.splitlines()

    connect = parse_postfix_line(lines[0])
    assert connect is not None
    assert connect.event == "connect"
    assert connect.queue_id is None
    assert "203.0.113.7" in connect.detail

    cleanup = parse_postfix_line(lines[1])
    assert cleanup is not None
    assert cleanup.queue_id == QID
    assert cleanup.event == "message_id"

    active = parse_postfix_line(lines[2])
    assert active is not None
    assert active.event == "queue_active"

    sent = parse_postfix_line(lines[3])
    assert sent is not None
    assert sent.event == "sent"
    assert "relay=" in sent.detail

    removed = parse_postfix_line(lines[4])
    assert removed is not None
    assert removed.event == "removed"

    # not a postfix line
    assert parse_postfix_line(lines[5]) is None


def test_parse_rspamd_line() -> None:
    line = (
        "Dec 20 21:10:05 mx1 rspamd[999]: (task) rspamd_task: qid: <3F2A1B9C4D5E>; "
        "from: <sender@example.net>; rcpt: <rcpt@example.org>; ip: 203.0.113.7; "
        "action: add header; score: 6.50/15.00"
    )
    event = parse_rspamd_line(line)
    assert event is not None
    assert event.queue_id == QID
    assert event.action == "add header"
    assert event.score == 6.5
    assert event.required_score == 15.0

    assert parse_rspamd_line("Dec 20 21:10:05 mx1 rspamd[999]: controller: stat") is None


def test_postfix_ingest_correlates_and_tracks_offset(
    tmp_path: Path, run_db: SessionFn
) -> None:
    log = tmp_path / "mail.log"
    log.write_text(POSTFIX_LOG)

    async def seed(session: AsyncSession) -> None:
        session.add(
            Message(
                uuid=uuidlib.uuid4(),
                sender="sender@example.net",
                postfix_queue_id=QID,
            )
        )

    run_db(seed)

    async def run(session: AsyncSession) -> dict[str, Any]:
        payload = await postfix_log_ingest(session, {"path": str(log), "offset": 0})
        rows = (
            await session.exec(select(MessageTransportEntry))
        ).all()
        return {
            "payload": payload,
            "count": len(rows),
            "message_ids": [row.message_id for row in rows],
            "events": [row.event for row in rows],
        }

    result = run_db(run)
    assert result["count"] == 5  # one per Postfix line, none for the dovecot line
    assert "connect" in result["events"]
    assert "sent" in result["events"]
    # the four qid lines correlate to the seeded message
    correlated = [mid for mid in result["message_ids"] if mid is not None]
    assert len(correlated) == 4
    # offset advanced past the whole file
    assert result["payload"]["offset"] == len(POSTFIX_LOG.encode())

    # second run from the new offset: no duplicates
    async def rerun(session: AsyncSession) -> int:
        await postfix_log_ingest(session, result["payload"])
        rows = (await session.exec(select(MessageTransportEntry))).all()
        return len(rows)

    assert run_db(rerun) == 5


def test_postfix_ingest_handles_rotation(tmp_path: Path, run_db: SessionFn) -> None:
    log = tmp_path / "mail.log"
    log.write_text(POSTFIX_LOG)

    async def first(session: AsyncSession) -> dict[str, Any]:
        return await postfix_log_ingest(session, {"path": str(log), "offset": 0})

    payload = run_db(first)

    # log rotated: file now smaller than the stored offset
    rotated = f"Dec 20 21:20:00 mx1 postfix/qmgr[1236]: {QID}: removed\n"
    log.write_text(rotated)

    async def second(session: AsyncSession) -> dict[str, Any]:
        return await postfix_log_ingest(session, payload)

    payload2 = run_db(second)
    assert payload2["offset"] == len(rotated.encode())


def test_rspamd_ingest_annotates_unscanned_message(
    tmp_path: Path, run_db: SessionFn
) -> None:
    log = tmp_path / "rspamd.log"
    log.write_text(
        "Dec 20 21:10:05 mx1 rspamd[999]: (task) rspamd_task: qid: <3F2A1B9C4D5E>; "
        "from: <sender@example.net>; rcpt: <rcpt@example.org>; ip: 203.0.113.7; "
        "action: reject; score: 20.00/15.00\n"
    )

    async def seed(session: AsyncSession) -> None:
        session.add(
            Message(uuid=uuidlib.uuid4(), sender="sender@example.net", postfix_queue_id=QID)
        )

    run_db(seed)

    async def run(session: AsyncSession) -> dict[str, Any]:
        payload = await rspamd_log_ingest(session, {"path": str(log), "offset": 0})
        message = (
            await session.exec(select(Message).where(Message.postfix_queue_id == QID))
        ).first()
        return {"payload": payload, "scanned": message.scanned, "score": message.score}

    result = run_db(run)
    assert result["scanned"] is True
    assert result["score"] == 20.0
    assert result["payload"]["offset"] > 0
