"""The three MVP signals (#238): first-contact, volume burst and
auth-conflict — plus the learn-to-trust wiring and the seed's
signal-awkward demo traffic."""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

import mailguardian.api.v1.messages as messages_module
import mailguardian.services.signal_defs as signal_defs
from mailguardian.api.deps import get_rspamd_controller_client
from mailguardian.config import Settings
from mailguardian.models import Message, MessageSignal, SenderTrust
from mailguardian.services import ingestion, seed, signals
from mailguardian.services.rspamd import RspamdCheckResult, RspamdSymbol
from mailguardian.services.signals import (
    SignalContext,
    SignalResult,
    ordered_signals,
)
from mailguardian.utils import utcnow
from tests.test_auth import auth_headers, bootstrap, login

SessionFn = Callable[[AsyncSession], Awaitable[Any]]


def _context(
    *,
    sender: str | None = "someone@example.net",
    trust: SenderTrust | None = None,
    recent: int = 0,
    symbols: dict[str, RspamdSymbol] | None = None,
    peers: dict[str, SignalResult] | None = None,
) -> SignalContext:
    return SignalContext(
        message=Message(sender=sender, sender_domain="example.net"),
        symbols=symbols or {},
        trust=trust,
        recent_count=recent,
        peers=peers or {},
    )


# --- registration ---------------------------------------------------------


def test_the_three_signals_register_in_dependency_order() -> None:
    names = [signal.name for signal in ordered_signals()]
    assert names.index("first_contact") < names.index("auth_conflict")
    assert set(names) >= {"first_contact", "volume_burst", "auth_conflict"}
    conflict = next(s for s in ordered_signals() if s.name == "auth_conflict")
    assert conflict.depends_on == ("first_contact",)


# --- first-contact ----------------------------------------------------------


def test_first_contact_fires_only_for_strangers() -> None:
    signal = signal_defs.FirstContact()

    empty = signal.evaluate(_context(sender=None))
    assert not empty.fired

    stranger = signal.evaluate(_context(sender="new@example.net"))
    assert stranger.fired
    assert stranger.score_contribution == signal_defs.FIRST_CONTACT_WEIGHT
    assert "first message" in stranger.explanation
    assert "new@example.net" in stranger.explanation

    known = signal.evaluate(
        _context(
            trust=SenderTrust(
                sender="someone@example.net",
                message_count=7,
                learned_spam=1,
                learned_ham=2,
                first_seen_at=utcnow() - timedelta(days=3),
            )
        )
    )
    assert not known.fired
    assert known.score_contribution == 0.0
    assert "7 messages" in known.explanation
    assert "spam 1×" in known.explanation


# --- volume burst ------------------------------------------------------------


def test_volume_burst_needs_a_minimum_recent_count() -> None:
    signal = signal_defs.VolumeBurst()
    quiet = signal.evaluate(_context(recent=signal_defs.BURST_MIN_MESSAGES - 1))
    assert not quiet.fired
    assert "nothing unusual" in quiet.explanation


def test_volume_burst_fires_for_historyless_flooding() -> None:
    signal = signal_defs.VolumeBurst()
    result = signal.evaluate(_context(recent=12, trust=None))
    assert result.fired
    assert result.score_contribution == signal_defs.VOLUME_BURST_WEIGHT
    assert "no history at all" in result.explanation


def test_volume_burst_fires_when_the_pace_spikes() -> None:
    signal = signal_defs.VolumeBurst()
    # 12 messages over 10 hours is a pace of 1.2/hour; 9 in the last
    # hour is 7.5× that — a burst.
    trust = SenderTrust(
        sender="alerts@example.net",
        message_count=12,
        first_seen_at=utcnow() - timedelta(hours=10),
    )
    result = signal.evaluate(_context(trust=trust, recent=9))
    assert result.fired
    assert "usual pace" in result.explanation


def test_volume_burst_stays_quiet_within_the_usual_pace() -> None:
    signal = signal_defs.VolumeBurst()
    # A busy newsletter: 120 in 10 hours, 9 in the last hour — 0.75×.
    trust = SenderTrust(
        sender="news@example.net",
        message_count=120,
        first_seen_at=utcnow() - timedelta(hours=10),
    )
    result = signal.evaluate(_context(trust=trust, recent=9))
    assert not result.fired
    assert "within the usual pace" in result.explanation


def test_volume_burst_tolerates_naive_timestamps() -> None:
    """SQLite returns naive datetimes; the comparison must not crash."""
    signal = signal_defs.VolumeBurst()
    naive = utcnow().replace(tzinfo=None) - timedelta(hours=10)
    trust = SenderTrust(sender="alerts@example.net", message_count=12, first_seen_at=naive)
    result = signal.evaluate(_context(trust=trust, recent=9))
    assert result.fired


# --- auth-conflict -------------------------------------------------------------


def _auth_symbols() -> dict[str, RspamdSymbol]:
    return {
        "R_SPF_ALLOW": RspamdSymbol(name="spf", score=-0.2),
        "R_DKIM_ALLOW": RspamdSymbol(name="dkim", score=-0.2),
        "DMARC_POLICY_ALLOW": RspamdSymbol(name="dmarc", score=-0.5),
    }


def test_auth_conflict_requires_scan_results() -> None:
    signal = signal_defs.AuthConflict()
    result = signal.evaluate(_context(peers={"first_contact": SignalResult(fired=True)}))
    assert not result.fired
    assert "No scan results" in result.explanation


def test_auth_conflict_requires_full_authentication() -> None:
    signal = signal_defs.AuthConflict()
    incomplete = _auth_symbols()
    del incomplete["R_DKIM_ALLOW"]
    result = signal.evaluate(
        _context(
            symbols=incomplete,
            peers={"first_contact": SignalResult(fired=True)},
        )
    )
    assert not result.fired
    assert "did not fully pass" in result.explanation


def test_auth_conflict_stays_quiet_for_known_senders() -> None:
    signal = signal_defs.AuthConflict()
    result = signal.evaluate(
        _context(
            symbols=_auth_symbols(),
            peers={"first_contact": SignalResult(fired=False)},
        )
    )
    assert not result.fired
    assert "sender is known here" in result.explanation


def test_auth_conflict_fires_for_authenticated_strangers() -> None:
    signal = signal_defs.AuthConflict()
    result = signal.evaluate(
        _context(
            symbols=_auth_symbols(),
            peers={"first_contact": SignalResult(fired=True)},
        )
    )
    assert result.fired
    assert result.score_contribution == signal_defs.AUTH_CONFLICT_WEIGHT
    assert "spoofed or newly compromised" in result.explanation


# --- the consult with the real signals ------------------------------------------


def test_consult_runs_the_real_signals(run_db: SessionFn, tmp_path: Path) -> None:
    """One consult, all three signals: the authenticated stranger.

    No thresholds are snapshotted here, so the weight is recorded but
    the verdict stands — the escalation itself is covered by the
    framework tests.
    """
    settings = Settings(_env_file=None, message_store_dir=str(tmp_path / "store"))
    result = RspamdCheckResult(
        action="no action",
        score=1.0,
        required_score=15.0,
        symbols={
            "R_SPF_ALLOW": RspamdSymbol(name="spf", score=-0.2),
            "R_DKIM_ALLOW": RspamdSymbol(name="dkim", score=-0.2),
            "DMARC_POLICY_ALLOW": RspamdSymbol(name="dmarc", score=-0.5),
        },
    )

    async def run(session: AsyncSession) -> dict[str, Any]:
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender="stranger@example.net",
            recipients=["victim@example.org"],
            client_ip=None,
            client_hostname=None,
            headers=[("From", "stranger@example.net")],
            raw=b"From: stranger@example.net\r\n\r\nhello\r\n",
            result=result,
            queue_id=None,
        )
        outcome = await signals.consult(
            session,
            message=message,
            symbols=result.symbols,
            raw=b"From: stranger@example.net\r\n\r\nhello\r\n",
            settings=settings,
        )
        rows = (
            await session.exec(
                select(MessageSignal).where(MessageSignal.message_id == message.id)
            )
        ).all()
        return {
            "weight": outcome.weight,
            "verdict": message.verdict,
            "rows": {row.name: (row.fired, row.score_contribution) for row in rows},
        }

    state = run_db(run)
    assert state["weight"] == pytest.approx(2.0)  # first-contact + auth-conflict
    assert state["verdict"] == "deliver"
    assert state["rows"]["first_contact"] == (True, signal_defs.FIRST_CONTACT_WEIGHT)
    assert state["rows"]["volume_burst"] == (False, 0.0)
    assert state["rows"]["auth_conflict"] == (True, signal_defs.AUTH_CONFLICT_WEIGHT)


# --- learn feeds trust -------------------------------------------------------------


class LearningController:
    """A stand-in controller worker that always learns."""

    async def learn_spam(self, raw: bytes, **kwargs: Any) -> bool:
        return True

    async def learn_ham(self, raw: bytes, **kwargs: Any) -> bool:
        return True

    async def aclose(self) -> None:
        return None


def test_mark_spam_feeds_the_trust_db(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    settings = Settings(_env_file=None, message_store_dir=str(tmp_path / "store"))
    monkeypatch.setattr(messages_module, "get_settings", lambda: settings)
    client.app.dependency_overrides[get_rspamd_controller_client] = (
        lambda: LearningController()
    )

    async def seed_message(session: AsyncSession) -> Message:
        return await ingestion.register_message(
            session,
            settings=settings,
            sender="spammer@example.net",
            recipients=["victim@example.org"],
            client_ip=None,
            client_hostname=None,
            headers=[("From", "spammer@example.net"), ("Subject", "Spammy offer")],
            raw=b"From: spammer@example.net\r\n\r\nbuy things\r\n",
            result=RspamdCheckResult(action="no action", score=1.0),
            queue_id=None,
        )

    message = run_db(seed_message)
    bootstrap(client)
    token = login(client).json()["token"]

    response = client.post(
        f"/api/v1/messages/{message.uuid}/mark-spam", headers=auth_headers(token)
    )
    assert response.status_code == 200, response.text

    async def check(session: AsyncSession) -> SenderTrust | None:
        return (
            await session.exec(
                select(SenderTrust).where(SenderTrust.sender == "spammer@example.net")
            )
        ).first()

    trust = run_db(check)
    assert trust is not None
    assert trust.learned_spam == 1
    assert trust.learned_ham == 0


def test_record_learn_creates_the_row_when_missing(run_db: SessionFn) -> None:
    async def run(session: AsyncSession) -> SenderTrust | None:
        message = Message(
            sender="Unknown@Example.Net",
            sender_domain="example.net",
            domain_id=None,
            recipients=["victim@example.org"],
            created_at=utcnow() - timedelta(days=1),
        )
        session.add(message)
        await session.flush()
        await signals.record_learn(session, message=message, learned="ham")
        await session.commit()
        return (
            await session.exec(
                select(SenderTrust).where(SenderTrust.sender == "unknown@example.net")
            )
        ).first()

    trust = run_db(run)
    assert trust is not None
    assert trust.learned_ham == 1
    assert trust.message_count == 0  # learn feedback is not a sighting


# --- the seed's signal-awkward traffic -----------------------------------------------


def test_seed_builds_signal_cases(
    tmp_path: Path, run_db: Callable[[SessionFn], Any]
) -> None:
    settings = Settings(_env_file=None, message_store_dir=str(tmp_path / "store"))

    async def plant(session: AsyncSession) -> Any:
        return await seed.seed_demo_data(session, settings, messages=120)

    summary = run_db(plant)

    # Verified from a fresh session — the seed's own session holds a
    # mixed identity map (CONVENTIONS trap: naive and aware flavors).
    async def verify(session: AsyncSession) -> dict[str, Any]:
        messages = (await session.exec(select(Message))).all()
        trust_rows = (await session.exec(select(SenderTrust))).all()
        by_sender = {row.sender: row for row in trust_rows}
        signals_rows = (await session.exec(select(MessageSignal))).all()

        def message_from(sender: str) -> Message:
            found = [m for m in messages if m.sender == sender]
            return max(found, key=lambda m: m.created_at)

        flagship = message_from(seed.AUTH_STRANGER)
        flagship_rows = [s for s in signals_rows if s.message_id == flagship.id]
        burst = message_from(seed.BURST_SENDER)
        burst_rows = [s for s in signals_rows if s.message_id == burst.id]
        newcomer = message_from(seed.NEW_SENDER)
        newcomer_rows = [s for s in signals_rows if s.message_id == newcomer.id]
        return {
            "trust": by_sender,
            "trust_rows": trust_rows,
            "flagship": flagship,
            "flagship_rows": {s.name: s.fired for s in flagship_rows},
            "burst_rows": {s.name: s.fired for s in burst_rows},
            "newcomer_rows": {s.name: s.fired for s in newcomer_rows},
        }

    state = run_db(verify)

    # Trust was folded from the seeded traffic: the calm regular has a
    # week of history, the burst sender 12 messages, the stranger one
    # learned-spam mark (on the domain the marked message went to).
    calm = state["trust"][seed.CALM_SENDER]
    assert calm.message_count == 25
    burst_trust = state["trust"][seed.BURST_SENDER]
    assert burst_trust.message_count == 12
    stranger_rows = [
        row for row in state["trust_rows"]
        if row.sender == "stranger@unknown.example"
    ]
    assert sum(row.learned_spam for row in stranger_rows) == 1

    # The flagship: Rspamd delivered it at 3.0, the signals added 2.0
    # (first-contact 0.5 + auth-conflict 1.5) and 5.0 crosses the demo
    # quarantine line.
    flagship = state["flagship"]
    assert flagship.rspamd_verdict == "deliver"
    assert flagship.verdict == "quarantine"
    assert flagship.signal_weight == pytest.approx(2.0)
    assert state["flagship_rows"] == {
        "first_contact": True,
        "volume_burst": False,
        "auth_conflict": True,
    }

    # The burst: quiet first-contact (the sender is known since this
    # morning), loud volume.
    assert state["burst_rows"] == {
        "first_contact": False,
        "volume_burst": True,
        "auth_conflict": False,
    }

    # The newcomer: first-contact only.
    assert state["newcomer_rows"] == {
        "first_contact": True,
        "volume_burst": False,
        "auth_conflict": False,
    }

    # Five consulted messages × three signals, all recorded.
    assert summary.signals == 15
