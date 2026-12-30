"""Milter decision-path tests, without a socket."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import purepythonmilter as ppm
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.milter import MilterMessageState, assemble_raw, process_message
from mailguardian.services.rspamd import RspamdCheckResult, RspamdSymbol

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

HEADERS = [
    ("From", "spammer@example.net"),
    ("Subject", "folded"),
    ("", "continuation line"),
]
BODY = [b"line one\r\n", b"line two\r\n"]


def state(**kwargs: Any) -> MilterMessageState:
    base = {
        "client_ip": "203.0.113.7",
        "client_hostname": "mail.example.net",
        "helo": "mail.example.net",
        "sender": "spammer@example.net",
        "recipients": ["victim@example.org"],
        "headers": HEADERS,
        "body_chunks": BODY,
        "queue_id": "3F2A1B9C4D5E",
    }
    base.update(kwargs)
    return MilterMessageState(**base)


def result(action: str) -> RspamdCheckResult:
    return RspamdCheckResult(
        action=action, score=9.0, required_score=15.0,
        symbols={"SYM": RspamdSymbol(name="sym", score=1.0)},
    )


class FakeRspamd:
    """Stub client recording calls, returning a canned verdict."""

    def __init__(self, action: str = "no action") -> None:
        self.action = action
        self.calls: list[str] = []

    async def check_v2(self, raw: bytes, **kwargs: Any) -> RspamdCheckResult:
        self.calls.append("check_v2")
        return result(self.action)

    async def aclose(self) -> None:
        self.calls.append("aclose")


def test_assemble_raw_reconstructs_message() -> None:
    raw = assemble_raw(state())
    assert b"From: spammer@example.net\r\n" in raw
    assert b"Subject: folded\r\n continuation line\r\n" in raw
    assert raw.endswith(b"line one\r\nline two\r\n")


def run_process(
    db_url: str,
    tmp_path: Path,
    rspamd: Any,
    message_state: MilterMessageState,
    *,
    node_id: int | None = None,
) -> Any:
    settings = Settings(_env_file=None, message_store_dir=str(tmp_path / "store"))

    async def main() -> Any:
        engine = create_async_engine(db_url)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        try:
            return await process_message(
                message_state,
                settings=settings,
                rspamd_factory=lambda: rspamd,
                session_factory=factory,
                node_id=node_id,
            )
        finally:
            await engine.dispose()

    return asyncio.run(main())


def test_deliver_verdict_accepts(db_url: str, tmp_path: Path) -> None:
    response = run_process(db_url, tmp_path, FakeRspamd("no action"), state())
    assert isinstance(response, ppm.Accept)


def test_reject_verdict_rejects(db_url: str, tmp_path: Path) -> None:
    response = run_process(db_url, tmp_path, FakeRspamd("reject"), state())
    assert isinstance(response, ppm.Reject)


def test_quarantine_verdict_discards_after_storing(db_url: str, tmp_path: Path) -> None:
    response = run_process(db_url, tmp_path, FakeRspamd("quarantine"), state())
    assert isinstance(response, ppm.DiscardMessage)
    stored = list((tmp_path / "store").rglob("*.eml"))
    assert len(stored) == 1
    assert b"folded" in stored[0].read_bytes()


def test_add_header_verdict_appends_headers(db_url: str, tmp_path: Path) -> None:
    response = run_process(db_url, tmp_path, FakeRspamd("add header"), state())
    assert isinstance(response, ppm.Continue)
    assert any(isinstance(m, ppm.AppendHeader) for m in response.manipulations)


def test_registered_message_carries_its_node(db_url: str, tmp_path: Path) -> None:
    """A node's milter registers the message as that node's mail (#240)."""
    from sqlmodel import select

    from mailguardian.models import Message, Node

    async def seed_node() -> int:
        engine = create_async_engine(db_url)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        try:
            async with factory() as session:
                node = Node(hostname="mx2.example.org", kind="agent")
                session.add(node)
                await session.commit()
                await session.refresh(node)
                return node.id
        finally:
            await engine.dispose()

    node_id = asyncio.run(seed_node())
    response = run_process(
        db_url, tmp_path, FakeRspamd("no action"), state(), node_id=node_id
    )
    assert isinstance(response, ppm.Accept)

    async def fetch_message() -> Message:
        engine = create_async_engine(db_url)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        try:
            async with factory() as session:
                message = (
                    await session.exec(
                        select(Message).where(Message.postfix_queue_id == "3F2A1B9C4D5E")
                    )
                ).first()
                assert message is not None
                return message
        finally:
            await engine.dispose()

    message = asyncio.run(fetch_message())
    assert message.node_id == node_id


def test_transient_action_tempfails(db_url: str, tmp_path: Path) -> None:
    response = run_process(db_url, tmp_path, FakeRspamd("greylist"), state())
    assert isinstance(response, ppm.TempFailWithCode)
    assert response.primary_code[0] == 4


def test_rspamd_unreachable_tempfails(db_url: str, tmp_path: Path) -> None:
    class Down:
        async def check_v2(self, raw: bytes, **kwargs: Any) -> RspamdCheckResult:
            from mailguardian.services.rspamd import RspamdError

            raise RspamdError("connection refused")

        async def aclose(self) -> None:
            pass

    response = run_process(db_url, tmp_path, Down(), state())
    assert isinstance(response, ppm.TempFailWithCode)


def test_allow_listed_message_still_consults_rspamd(
    db_url: str, tmp_path: Path, run_db: SessionFn
) -> None:
    """Rspamd owns the Verdict, including the live allow/block maps.

    A DB allow entry no longer short-circuits the scan: Rspamd is
    always consulted, and its multimap symbol is what marks the
    message allow-listed.
    """
    from mailguardian.models import ListEntry

    async def seed(session: AsyncSession) -> None:
        session.add(ListEntry(kind="allow", entry_type="sender", value="spammer@example.net"))

    run_db(seed)

    class AllowingRspamd:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def check_v2(self, raw: bytes, **kwargs: Any) -> RspamdCheckResult:
            self.calls.append("check_v2")
            return RspamdCheckResult(
                action="no action",
                score=-1.0,
                required_score=15.0,
                symbols={"MG_ALLOW_SENDER": RspamdSymbol(name="allow", score=0.0)},
            )

        async def aclose(self) -> None:
            pass

    rspamd = AllowingRspamd()
    response = run_process(db_url, tmp_path, rspamd, state())
    assert isinstance(response, ppm.Accept)
    assert rspamd.calls == ["check_v2"]


def test_internal_error_tempfails(tmp_path: Path) -> None:
    class ExplodingSession:
        def __call__(self) -> "ExplodingSession":
            return self

        async def __aenter__(self) -> "ExplodingSession":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def exec(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("database exploded")

    settings = Settings(_env_file=None, message_store_dir=str(tmp_path / "store"))

    async def main() -> Any:
        from mailguardian.milter import process_with_safety

        return await process_with_safety(
            state(),
            settings=settings,
            rspamd_factory=FakeRspamd,
            session_factory=ExplodingSession,
        )

    response = asyncio.run(main())
    assert isinstance(response, ppm.TempFailWithCode)
