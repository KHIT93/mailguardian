"""Signal Engine framework tests (#237): registry, weight, escalation,
the milter's in-line consult, state maintenance and the API surface."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import purepythonmilter as ppm
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.milter import MilterMessageState, process_message
from mailguardian.models import (
    Message,
    MessageSignal,
    MetricThresholds,
    SenderTrust,
)
from mailguardian.services import ingestion
from mailguardian.services.rspamd import (
    RspamdActionThreshold,
    RspamdCheckResult,
    RspamdError,
    RspamdSymbol,
)
from mailguardian.services.signals import (
    Signal,
    SignalConfigError,
    SignalResult,
    consult,
    escalate_verdict,
    evaluate_message,
    maintain_state,
    ordered_signals,
    quarantine_weight,
    register_signal,
)
from mailguardian.utils import utcnow
from tests.test_auth import auth_headers, bootstrap

SessionFn = Callable[[AsyncSession], Awaitable[Any]]


class FiringSignal(Signal):
    """A test signal that always fires with a fixed contribution."""

    def __init__(self, name: str = "tests.firing", contribution: float = 1.5) -> None:
        self.name = name  # type: ignore[assignment]
        self.contribution = contribution

    def evaluate(self, context: Any) -> SignalResult:
        return SignalResult(
            fired=True,
            score_contribution=self.contribution,
            explanation="It looked wrong.",
        )


@pytest.fixture
def registry():
    """Isolate the signal registry: empty for this test, restored after.

    The milter's import registers the real MVP signals (#238); the
    framework tests register their own and must not see them.
    """
    from mailguardian.services import signals as signals_service

    saved = dict(signals_service._signals)
    signals_service._signals.clear()
    yield signals_service
    signals_service._signals.clear()
    signals_service._signals.update(saved)


# --- Registry -----------------------------------------------------------


@pytest.mark.usefixtures("registry")
def test_ordered_signals_run_dependencies_first( run_db: SessionFn) -> None:
    class First(Signal):
        name = "tests.first"

        def evaluate(self, context: Any) -> SignalResult:
            return SignalResult(fired=True, score_contribution=0.5, explanation="base")

    class Composite(Signal):
        name = "tests.composite"
        depends_on = ("tests.first",)

        def evaluate(self, context: Any) -> SignalResult:
            peer = context.peers["tests.first"]
            return SignalResult(
                fired=peer.fired,
                score_contribution=1.0,
                explanation="composite saw the base fire",
            )

    register_signal(First())
    register_signal(Composite())

    async def seed(session: AsyncSession) -> Message:
        message = Message(sender="someone@example.net", recipients=["victim@example.org"])
        session.add(message)
        await session.flush()
        return message

    message = run_db(seed)

    async def evaluate(session: AsyncSession) -> list[str]:
        refreshed = await session.get(Message, message.id)
        assert refreshed is not None
        pairs = await evaluate_message(session, message=refreshed, symbols={})
        return [signal.name for signal, _ in pairs]

    assert run_db(evaluate) == ["tests.first", "tests.composite"]


@pytest.mark.usefixtures("registry")
def test_unknown_dependency_raises() -> None:
    class Orphan(Signal):
        name = "tests.orphan"
        depends_on = ("tests.missing",)

        def evaluate(self, context: Any) -> SignalResult:
            return SignalResult(fired=False)

    register_signal(Orphan())
    with pytest.raises(SignalConfigError, match="tests.missing"):
        ordered_signals()


@pytest.mark.usefixtures("registry")
def test_dependency_cycle_raises() -> None:
    class A(Signal):
        name = "tests.a"
        depends_on = ("tests.b",)

        def evaluate(self, context: Any) -> SignalResult:
            return SignalResult(fired=False)

    class B(Signal):
        name = "tests.b"
        depends_on = ("tests.a",)

        def evaluate(self, context: Any) -> SignalResult:
            return SignalResult(fired=False)

    register_signal(A())
    register_signal(B())
    with pytest.raises(SignalConfigError, match="cycle"):
        ordered_signals()


# --- Weight and escalation ----------------------------------------------


def test_quarantine_weight_floors_at_zero_and_caps() -> None:
    calm = [SignalResult(fired=True, score_contribution=-2.0)]
    assert quarantine_weight(calm, max_weight=3.0) == 0.0

    loud = [SignalResult(fired=True, score_contribution=4.0)]
    assert quarantine_weight(loud, max_weight=3.0) == 3.0

    quiet = [
        SignalResult(fired=False, score_contribution=5.0),
        SignalResult(fired=True, score_contribution=1.25),
    ]
    assert quarantine_weight(quiet, max_weight=3.0) == 1.25


@pytest.mark.parametrize(
    ("verdict", "score", "weight", "add_header", "quarantine", "expected"),
    [
        # Crossing the quarantine threshold escalates all the way.
        ("deliver", 5.0, 2.0, 4.0, 6.0, "quarantine"),
        ("add_header", 5.0, 2.0, 4.0, 6.0, "quarantine"),
        # Crossing only the add-header threshold annotates.
        ("deliver", 4.0, 1.0, 4.0, 6.0, "add_header"),
        # Below every threshold: Rspamd's verdict stands.
        ("deliver", 3.0, 0.5, 4.0, 6.0, "deliver"),
        ("add_header", 5.0, 0.5, 4.0, 6.0, "add_header"),
        # The Signal Engine never rejects, and never de-escalates.
        ("reject", 5.0, 9.0, 4.0, 6.0, "reject"),
        ("quarantine", 5.0, 9.0, 4.0, 6.0, "quarantine"),
        # Fail open: no score or no thresholds means no adjustment.
        ("deliver", None, 9.0, 4.0, 6.0, "deliver"),
        ("deliver", 5.0, 9.0, None, None, "deliver"),
        ("deliver", 5.0, 2.0, 6.0, None, "add_header"),
    ],
)
def test_escalate_verdict_is_additive_and_upward_only(
    verdict: str | None,
    score: float | None,
    weight: float,
    add_header: float | None,
    quarantine: float | None,
    expected: str | None,
) -> None:
    assert (
        escalate_verdict(
            verdict,
            score,
            weight,
            add_header_score=add_header,
            quarantine_score=quarantine,
        )
        == expected
    )


# --- The milter's in-line consult ----------------------------------------


def _scan(action: str, score: float) -> RspamdCheckResult:
    return RspamdCheckResult(
        action=action,
        score=score,
        required_score=15.0,
        symbols={"SYM": RspamdSymbol(name="sym", score=1.0)},
    )


def _seed_thresholds(run_db: SessionFn) -> None:
    async def seed(session: AsyncSession) -> None:
        session.add(
            MetricThresholds(
                id=1, add_header_score=4.0, quarantine_score=6.0, reject_score=15.0
            )
        )

    run_db(seed)


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    return Settings(
        _env_file=None,
        message_store_dir=str(tmp_path / "store"),
        store_messages=False,
        **overrides,
    )


def _state() -> MilterMessageState:
    return MilterMessageState(
        client_ip="203.0.113.7",
        client_hostname="mail.example.net",
        helo="mail.example.net",
        sender="stranger@example.net",
        recipients=["victim@example.org"],
        headers=[("From", "stranger@example.net"), ("Subject", "hello")],
        body_chunks=[b"body\r\n"],
        queue_id="3F2A1B9C4D5E",
    )


class ScanRspamd:
    """A canned Rspamd whose verdict the test controls."""

    def __init__(self, action: str, score: float) -> None:
        self.result = _scan(action, score)

    async def check_v2(self, raw: bytes, **kwargs: Any) -> RspamdCheckResult:
        return self.result

    async def aclose(self) -> None:
        return None


def _run_milter(
    db_url: str,
    tmp_path: Path,
    rspamd: Any,
    **settings_overrides: Any,
) -> Any:
    settings = _settings(tmp_path, **settings_overrides)

    async def main() -> Any:
        engine = create_async_engine(db_url)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        try:
            return await process_message(
                _state(),
                settings=settings,
                rspamd_factory=lambda: rspamd,
                session_factory=factory,
            )
        finally:
            await engine.dispose()

    return asyncio.run(main())


@pytest.mark.usefixtures("registry")
@pytest.mark.usefixtures("registry")
def test_consult_records_rows_and_escalates_to_quarantine(
    run_db: SessionFn, tmp_path: Path
) -> None:
    """The full consult: rows recorded, weight applied, copy stored."""
    _seed_thresholds(run_db)
    register_signal(FiringSignal(contribution=1.5))
    settings = _settings(tmp_path)
    result = _scan("no action", 5.0)

    async def seed_and_consult(session: AsyncSession) -> Message:
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender="stranger@example.net",
            recipients=["victim@example.org"],
            client_ip="203.0.113.7",
            client_hostname="mail.example.net",
            headers=[("From", "stranger@example.net")],
            raw=b"From: stranger@example.net\r\n\r\nbody\r\n",
            result=result,
            queue_id="3F2A1B9C4D5E",
        )
        outcome = await consult(
            session,
            message=message,
            symbols=result.symbols,
            raw=b"From: stranger@example.net\r\n\r\nbody\r\n",
            settings=settings,
        )
        assert outcome.weight == 1.5
        assert outcome.verdict == "quarantine"
        return message

    message = run_db(seed_and_consult)

    assert message.verdict == "quarantine"
    assert message.rspamd_verdict == "deliver"
    assert message.signal_weight == 1.5
    # store_messages is off: only the escalation stored the copy.
    assert message.stored_path is not None
    stored = Path(settings.message_store_dir) / message.stored_path
    assert stored.is_file()

    async def check(session: AsyncSession) -> list[MessageSignal]:
        return list(
            (
                await session.exec(
                    select(MessageSignal).where(MessageSignal.message_id == message.id)
                )
            ).all()
        )

    rows = run_db(check)
    assert [(r.name, r.fired, r.score_contribution, r.explanation) for r in rows] == [
        ("tests.firing", True, 1.5, "It looked wrong.")
    ]


@pytest.mark.usefixtures("registry")
@pytest.mark.usefixtures("registry")
def test_consult_caps_the_weight(
    run_db: SessionFn, tmp_path: Path
) -> None:
    _seed_thresholds(run_db)
    register_signal(FiringSignal(contribution=10.0))
    settings = _settings(tmp_path, signals_max_weight=3.0)
    result = _scan("no action", 5.0)

    async def seed_and_consult(session: AsyncSession) -> float:
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender="stranger@example.net",
            recipients=["victim@example.org"],
            client_ip=None,
            client_hostname=None,
            headers=[],
            raw=b"body\r\n",
            result=result,
            queue_id=None,
        )
        outcome = await consult(
            session, message=message, symbols=result.symbols, raw=b"body\r\n",
            settings=settings,
        )
        return outcome.weight

    assert run_db(seed_and_consult) == 3.0


@pytest.mark.usefixtures("registry")
@pytest.mark.usefixtures("registry")
def test_milter_signals_escalate_deliver_to_quarantine(
    db_url: str, tmp_path: Path, run_db: SessionFn
) -> None:
    _seed_thresholds(run_db)
    register_signal(FiringSignal(contribution=1.5))

    response = _run_milter(db_url, tmp_path, ScanRspamd("no action", 5.0))
    assert isinstance(response, ppm.DiscardMessage)

    async def check(session: AsyncSession) -> Message:
        message = (
            await session.exec(select(Message).where(Message.sender == "stranger@example.net"))
        ).first()
        assert message is not None
        return message

    message = run_db(check)
    assert message.verdict == "quarantine"
    assert message.rspamd_verdict == "deliver"
    assert message.signal_weight == 1.5
    # The quarantined copy exists for the release flow.
    assert message.stored_path is not None


@pytest.mark.usefixtures("registry")
@pytest.mark.usefixtures("registry")
def test_milter_signals_annotate_deliver_to_add_header(
    db_url: str, tmp_path: Path, run_db: SessionFn
) -> None:
    _seed_thresholds(run_db)
    register_signal(FiringSignal(contribution=1.0))

    response = _run_milter(db_url, tmp_path, ScanRspamd("no action", 3.5))
    assert isinstance(response, ppm.Continue)
    signal_headers = [
        m for m in response.manipulations
        if isinstance(m, ppm.AppendHeader) and m.headername == "X-MailGuardian-Signals"
    ]
    assert len(signal_headers) == 1
    assert "tests.firing" in signal_headers[0].headertext


@pytest.mark.usefixtures("registry")
@pytest.mark.usefixtures("registry")
def test_milter_signal_failure_fails_open(
    db_url: str, tmp_path: Path, run_db: SessionFn
) -> None:
    _seed_thresholds(run_db)

    class Exploding(Signal):
        name = "tests.exploding"

        def evaluate(self, context: Any) -> SignalResult:
            raise RuntimeError("signal bug")

    register_signal(Exploding())

    response = _run_milter(db_url, tmp_path, ScanRspamd("no action", 5.0))
    assert isinstance(response, ppm.Accept)

    async def check(session: AsyncSession) -> tuple[Message | None, int]:
        message = (
            await session.exec(select(Message).where(Message.sender == "stranger@example.net"))
        ).first()
        signals = (await session.exec(select(MessageSignal))).all()
        return message, len(signals)

    message, signal_rows = run_db(check)
    assert message is not None
    assert message.verdict == "deliver"
    assert message.rspamd_verdict == "deliver"
    assert message.signal_weight == 0.0
    assert signal_rows == 0


@pytest.mark.usefixtures("registry")
@pytest.mark.usefixtures("registry")
def test_milter_signals_disabled_leaves_verdict_alone(
    db_url: str, tmp_path: Path, run_db: SessionFn
) -> None:
    _seed_thresholds(run_db)
    register_signal(FiringSignal(contribution=9.0))

    response = _run_milter(
        db_url, tmp_path, ScanRspamd("no action", 5.0), signals_enabled=False
    )
    assert isinstance(response, ppm.Accept)

    async def check(session: AsyncSession) -> Message:
        message = (
            await session.exec(select(Message).where(Message.sender == "stranger@example.net"))
        ).first()
        assert message is not None
        return message

    message = run_db(check)
    assert message.verdict == "deliver"
    assert message.signal_weight == 0.0


# --- State maintenance (signals.run) -------------------------------------


class FakeController:
    """A canned controller worker for threshold refresh."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    async def action_thresholds(self) -> list[RspamdActionThreshold]:
        if self.fail:
            raise RspamdError("controller down")
        return [
            RspamdActionThreshold(action="add header", value=4.0),
            RspamdActionThreshold(action="quarantine", value=6.0),
            RspamdActionThreshold(action="reject", value=15.0),
        ]

    async def aclose(self) -> None:
        return None


def _message(sender: str | None, when: Any = None) -> Message:
    return Message(
        sender=sender,
        sender_domain=sender.rsplit("@", 1)[1] if sender and "@" in sender else None,
        recipients=["victim@example.org"],
        created_at=when or utcnow(),
    )


def test_maintain_state_builds_trust_and_advances_cursor(
    run_db: SessionFn,
) -> None:
    early = utcnow()
    late = utcnow()

    async def seed(session: AsyncSession) -> None:
        session.add(_message("Known@example.net", early))
        session.add(_message("known@example.net", late))
        session.add(_message("other@example.net", late))
        session.add(_message(None))

    run_db(seed)

    settings = Settings(_env_file=None)

    async def run(session: AsyncSession) -> dict[str, Any]:
        return await maintain_state(
            session, {"cursor": 0}, controller=FakeController(), settings=settings
        )

    payload = run_db(run)

    async def check(session: AsyncSession) -> dict[str, Any]:
        rows = (await session.exec(select(SenderTrust))).all()
        by_sender = {row.sender: row for row in rows}
        snapshot = await session.get(MetricThresholds, 1)
        return {
            "known": by_sender.get("known@example.net"),
            "other": by_sender.get("other@example.net"),
            "snapshot": snapshot,
            "cursor": payload["cursor"],
            "messages": len(
                (await session.exec(select(Message))).all()
            ),
        }

    state = run_db(check)
    # Senders are keyed case-insensitively; the senderless message is
    # not tracked.
    assert state["known"] is not None and state["known"].message_count == 2
    assert state["known"].sender_domain == "example.net"
    assert state["other"] is not None and state["other"].message_count == 1
    assert state["snapshot"] is not None
    assert state["snapshot"].quarantine_score == 6.0
    assert state["snapshot"].add_header_score == 4.0
    assert state["cursor"] == state["messages"]  # every message processed

    # A second pass with the advanced cursor folds nothing new in.
    async def run_again(session: AsyncSession) -> dict[str, Any]:
        return await maintain_state(
            session, payload, controller=FakeController(), settings=settings
        )

    run_db(run_again)

    async def recount(session: AsyncSession) -> dict[str, int]:
        rows = (await session.exec(select(SenderTrust))).all()
        return {row.sender: row.message_count for row in rows}

    assert run_db(recount) == {
        "known@example.net": 2,
        "other@example.net": 1,
    }


def test_maintain_state_keeps_snapshot_when_controller_is_down(
    run_db: SessionFn,
) -> None:
    async def seed(session: AsyncSession) -> None:
        session.add(MetricThresholds(id=1, quarantine_score=6.0))

    run_db(seed)

    settings = Settings(_env_file=None)

    async def run(session: AsyncSession) -> dict[str, Any]:
        return await maintain_state(
            session, {"cursor": 0}, controller=FakeController(fail=True), settings=settings
        )

    payload = run_db(run)
    assert payload["last_summary"]["thresholds_refreshed"] is False

    async def check(session: AsyncSession) -> MetricThresholds:
        snapshot = await session.get(MetricThresholds, 1)
        assert snapshot is not None
        return snapshot

    assert run_db(check).quarantine_score == 6.0


def test_maintain_state_prunes_stale_trust(run_db: SessionFn) -> None:
    from datetime import timedelta

    async def seed(session: AsyncSession) -> None:
        session.add(
            SenderTrust(
                sender="gone@example.net",
                last_seen_at=utcnow() - timedelta(days=400),
                first_seen_at=utcnow() - timedelta(days=400),
            )
        )
        session.add(SenderTrust(sender="active@example.net"))

    run_db(seed)

    settings = Settings(_env_file=None, signals_trust_retention_days=365)

    async def run(session: AsyncSession) -> dict[str, Any]:
        return await maintain_state(
            session, {"cursor": 0}, controller=FakeController(fail=True), settings=settings
        )

    payload = run_db(run)
    assert payload["last_summary"]["trust_pruned"] == 1

    async def check(session: AsyncSession) -> list[str]:
        return [row.sender for row in (await session.exec(select(SenderTrust))).all()]

    assert run_db(check) == ["active@example.net"]


# --- API surface ---------------------------------------------------------


def _seed_adjusted_message(run_db: SessionFn) -> Message:
    async def seed(session: AsyncSession) -> Message:
        message = Message(
            sender="stranger@example.net",
            sender_domain="example.net",
            recipients=["victim@example.org"],
            subject="hello",
            verdict="quarantine",
            rspamd_verdict="deliver",
            score=5.0,
            signal_weight=2.0,
        )
        session.add(message)
        await session.flush()
        session.add(
            MessageSignal(
                message_id=message.id,
                name="tests.firing",
                fired=True,
                score_contribution=2.0,
                explanation="It looked wrong.",
            )
        )
        return message

    return run_db(seed)


def test_message_detail_exposes_signals(client: Any, run_db: SessionFn) -> None:
    message = _seed_adjusted_message(run_db)
    token = bootstrap(client)["token"]

    response = client.get(
        f"/api/v1/messages/{message.uuid}", headers=auth_headers(token)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["message"]["rspamd_verdict"] == "deliver"
    assert body["message"]["verdict"] == "quarantine"
    assert body["message"]["signal_weight"] == 2.0
    assert [
        (s["name"], s["fired"], s["explanation"]) for s in body["signals"]
    ] == [("tests.firing", True, "It looked wrong.")]


def test_bulk_delete_removes_signal_rows(client: Any, run_db: SessionFn) -> None:
    message = _seed_adjusted_message(run_db)
    token = bootstrap(client)["token"]

    response = client.post(
        "/api/v1/messages/bulk-delete",
        json={"uuids": [str(message.uuid)]},
        headers=auth_headers(token),
    )
    assert response.status_code == 200, response.text
    assert response.json()["deleted"] == [str(message.uuid)]

    async def check(session: AsyncSession) -> tuple[int, int]:
        messages = (await session.exec(select(Message))).all()
        signals = (await session.exec(select(MessageSignal))).all()
        return len(messages), len(signals)

    assert run_db(check) == (0, 0)
