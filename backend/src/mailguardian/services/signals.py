"""The Signal Engine framework (GLOSSARY: Signal, Signal Engine,
Quarantine Weight).

Rspamd owns the Verdict; signals only adjust it, additively. Two
cooperating halves keep that both local and fast:

- **State maintenance** — the ``signals.run`` scheduler job consumes
  message metadata from Postgres and maintains the consult state:
  sender trust rows and the metric threshold snapshot.
- **In-line consult** — at decision time the milter loads that state
  (a couple of indexed reads), runs every registered signal in
  dependency order, records one ``MessageSignal`` row per signal and
  applies the summed weight to the quarantine decision.

Signals are pure functions of a :class:`SignalContext`: no I/O, no
clocks — everything they need is loaded for them, so the milter path
stays cheap and the signals stay testable. The whole path fails open:
missing state or a misbehaving signal leaves the weight unapplied and
Rspamd's verdict standing.
"""

import logging
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, ClassVar

from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import (
    DomainPolicy,
    Message,
    MessageSignal,
    MetricThresholds,
    SenderTrust,
)
from mailguardian.services import ingestion
from mailguardian.services.rspamd import RspamdSymbol
from mailguardian.utils import as_aware, utcnow

logger = logging.getLogger(__name__)

# One maintain_state pass folds at most this many new messages into
# trust; the next pass picks up the rest, so bursts drain gradually
# instead of holding one long transaction.
TRUST_BATCH = 1000

# Rspamd action names (note the space) → MetricThresholds columns,
# mirroring the Domain Policy render in services/policy.py.
ACTION_COLUMNS = {
    "add header": "add_header_score",
    "quarantine": "quarantine_score",
    "reject": "reject_score",
    "greylist": "greylist_score",
}


class SignalConfigError(Exception):
    """The registered signals cannot be ordered (unknown dependency or
    a cycle). Raised at wiring time, never per message."""


@dataclass
class SignalResult:
    """What one signal concluded about one message."""

    fired: bool
    score_contribution: float = 0.0
    # The human-readable explanation; the panel renders it as prose.
    explanation: str = ""


@dataclass
class SignalContext:
    """Everything a signal may look at — preloaded, no I/O.

    ``peers`` carries the results of the signals this one declared a
    dependency on, so composite signals (auth-conflict over
    first-contact) stay declarative.
    """

    message: Message
    symbols: Mapping[str, RspamdSymbol]
    trust: SenderTrust | None
    # Messages from this sender in the last hour, this one included —
    # the volume signal's window, counted across receiving domains.
    recent_count: int = 0
    peers: Mapping[str, SignalResult] = field(default_factory=dict)
    now: datetime = field(default_factory=utcnow)


class Signal(ABC):
    """One behavioral observation (GLOSSARY: Signal).

    ``evaluate`` must be a pure function of the context: fast, local,
    explainable. The name is the stable identifier the panel and the
    audit trail show; ``depends_on`` names other signals whose results
    this one consumes.
    """

    name: ClassVar[str]
    depends_on: ClassVar[tuple[str, ...]] = ()

    @abstractmethod
    def evaluate(self, context: SignalContext) -> SignalResult:
        """Observe the message; say whether the signal fired, what it
        contributes to the quarantine weight and why."""


_signals: dict[str, Signal] = {}


def register_signal(signal: Signal) -> Signal:
    """Register a signal under its name (idempotent for the same object)."""
    existing = _signals.get(signal.name)
    if existing is not None and existing is not signal:
        raise SignalConfigError(f"signal {signal.name!r} is already registered")
    _signals[signal.name] = signal
    return signal


def ordered_signals() -> list[Signal]:
    """Every registered signal, dependencies first.

    Unknown dependencies and cycles raise :class:`SignalConfigError` —
    a broken wiring should be loud, not silently reordered.
    """
    for signal in _signals.values():
        for dep in signal.depends_on:
            if dep not in _signals:
                raise SignalConfigError(
                    f"signal {signal.name!r} depends on unknown signal {dep!r}"
                )
    ordered: list[Signal] = []
    resolved: set[str] = set()
    remaining = list(_signals.values())
    while remaining:
        progressed = False
        for signal in list(remaining):
            if all(dep in resolved for dep in signal.depends_on):
                ordered.append(signal)
                resolved.add(signal.name)
                remaining.remove(signal)
                progressed = True
        if not progressed:
            names = ", ".join(sorted(s.name for s in remaining))
            raise SignalConfigError(f"signal dependency cycle among: {names}")
    return ordered


def quarantine_weight(
    results: Iterable[SignalResult], *, max_weight: float
) -> float:
    """The additive quarantine weight: fired contributions summed.

    Floored at zero — the Signal Engine never pulls a verdict back
    toward delivery — and capped at ``max_weight`` so one message can
    never be pushed by an unbounded amount.
    """
    total = sum(r.score_contribution for r in results if r.fired)
    return min(max(total, 0.0), max_weight)


def escalate_verdict(
    verdict: str | None,
    score: float | None,
    weight: float,
    *,
    add_header_score: float | None,
    quarantine_score: float | None,
) -> str | None:
    """Apply the weight to the verdict — upward only, never to reject.

    ``deliver`` may become ``add_header`` or ``quarantine``;
    ``add_header`` may become ``quarantine``; ``quarantine`` and
    ``reject`` never move (the Signal Engine never rejects on its own,
    and an already-quarantined message stays put). A missing score or
    missing thresholds leave the verdict alone: fail open.
    """
    if verdict not in ("deliver", "add_header"):
        return verdict
    if score is None or weight <= 0:
        return verdict
    adjusted = score + weight
    if quarantine_score is not None and adjusted >= quarantine_score:
        return "quarantine"
    if verdict == "deliver" and add_header_score is not None:
        if adjusted >= add_header_score:
            return "add_header"
    return verdict


def _trust_query(domain_id: int | None, sender: str):
    """The trust-row query for one receiving domain and sender.

    ``domain_id`` NULL keys the sender seen with no known receiving
    domain; SQLAlchemy's ``.is_()`` only works with None, so the
    comparison branches instead.
    """
    query = select(SenderTrust).where(SenderTrust.sender == sender)
    if domain_id is None:
        return query.where(SenderTrust.domain_id.is_(None))
    return query.where(SenderTrust.domain_id == domain_id)


async def load_trust(
    session: AsyncSession, domain_id: int | None, sender: str | None
) -> SenderTrust | None:
    """The consult state for one sender on one receiving domain."""
    if not sender:
        return None
    return (await session.exec(_trust_query(domain_id, sender.lower()))).first()


async def recent_hour_count(session: AsyncSession, sender: str | None) -> int:
    """How many messages this sender sent in the last hour.

    Counted across receiving domains, by the sender spelling as
    registered — the burst a compromised mailbox sends everywhere is
    more telling than the slice aimed at one domain.
    """
    if not sender:
        return 0
    since = utcnow() - timedelta(hours=1)
    count = (
        await session.exec(
            select(func.count())
            .select_from(Message)
            .where(Message.sender == sender, Message.created_at >= since)
        )
    ).one()
    return int(count)


async def record_learn(
    session: AsyncSession, *, message: Message, learned: str
) -> None:
    """Fold operator feedback into sender trust (GLOSSARY: Learn).

    The learn path teaches two teachers: Rspamd's Bayes classifier and
    the Signal Engine's trust DB — so a false negative from a trusted
    sender becomes visible in the signals. The caller commits.
    """
    if not message.sender:
        return
    sender = message.sender.lower()
    row = (await session.exec(_trust_query(message.domain_id, sender))).first()
    if row is None:
        row = SenderTrust(
            domain_id=message.domain_id,
            sender=sender,
            sender_domain=message.sender_domain,
            first_seen_at=message.created_at,
            last_seen_at=message.created_at,
            message_count=0,
        )
    if learned == "spam":
        row.learned_spam += 1
    else:
        row.learned_ham += 1
    session.add(row)


async def _thresholds_for(
    session: AsyncSession, domain_id: int | None
) -> tuple[float | None, float | None]:
    """The add-header and quarantine thresholds a message's weight is
    measured against: the Domain Policy override when the domain sets
    one, else the controller snapshot.

    Reading — never writing — is how signal threshold adjustments
    compose with Domain Policy (GLOSSARY: Domain Policy, Threshold).
    """
    add_header: float | None = None
    quarantine: float | None = None
    if domain_id is not None:
        policy = (
            await session.exec(
                select(DomainPolicy).where(DomainPolicy.domain_id == domain_id)
            )
        ).first()
        if policy is not None:
            add_header = policy.add_header_score
            quarantine = policy.quarantine_score
    snapshot = await session.get(MetricThresholds, 1)
    if snapshot is not None:
        add_header = add_header if add_header is not None else snapshot.add_header_score
        quarantine = (
            quarantine if quarantine is not None else snapshot.quarantine_score
        )
    return add_header, quarantine


@dataclass
class SignalOutcome:
    """What the in-line consult concluded and applied."""

    results: list[tuple[Signal, SignalResult]]
    weight: float
    verdict: str | None


async def evaluate_message(
    session: AsyncSession, *, message: Message, symbols: Mapping[str, RspamdSymbol]
) -> list[tuple[Signal, SignalResult]]:
    """Run every registered signal against one message, dependencies
    first, and return the (signal, result) pairs in execution order."""
    trust = await load_trust(session, message.domain_id, message.sender)
    recent = await recent_hour_count(session, message.sender)
    pairs: list[tuple[Signal, SignalResult]] = []
    by_name: dict[str, SignalResult] = {}
    for signal in ordered_signals():
        peers = {dep: by_name[dep] for dep in signal.depends_on}
        result = signal.evaluate(
            SignalContext(
                message=message,
                symbols=symbols,
                trust=trust,
                recent_count=recent,
                peers=peers,
            )
        )
        by_name[signal.name] = result
        pairs.append((signal, result))
    return pairs


async def consult(
    session: AsyncSession,
    *,
    message: Message,
    symbols: Mapping[str, RspamdSymbol],
    raw: bytes,
    settings: Settings,
) -> SignalOutcome:
    """The milter's in-line consult: evaluate, record, adjust.

    Persists one ``MessageSignal`` row per signal, sums the additive
    quarantine weight and escalates the message's verdict when the
    adjusted score crosses a threshold. Escalating to quarantine
    stores the copy the release flow needs. One consult, one
    transaction: the commit is included here.
    """
    pairs = await evaluate_message(session, message=message, symbols=symbols)
    for signal, result in pairs:
        session.add(
            MessageSignal(
                message_id=message.id,
                name=signal.name,
                fired=result.fired,
                score_contribution=result.score_contribution,
                explanation=result.explanation or None,
            )
        )
    weight = quarantine_weight(
        (result for _, result in pairs), max_weight=settings.signals_max_weight
    )
    add_header_score, quarantine_score = await _thresholds_for(
        session, message.domain_id
    )
    verdict = escalate_verdict(
        message.verdict,
        message.score,
        weight,
        add_header_score=add_header_score,
        quarantine_score=quarantine_score,
    )
    message.signal_weight = weight
    if verdict != message.verdict:
        logger.info(
            "Signals adjusted message %s: %s → %s (weight +%.2f)",
            message.uuid,
            message.verdict,
            verdict,
            weight,
        )
        message.verdict = verdict
        if verdict == "quarantine" and message.stored_path is None:
            message.stored_path = ingestion.store_raw_message(
                settings, str(message.uuid), raw
            )
    session.add(message)
    await session.commit()
    await session.refresh(message)
    return SignalOutcome(results=pairs, weight=weight, verdict=verdict)


async def _refresh_thresholds(
    session: AsyncSession, controller: Any
) -> bool:
    """Refresh the metric threshold snapshot from the controller.

    Best-effort: when the controller is unreachable the previous
    snapshot stands (the milter fails open without one).
    """
    try:
        thresholds = await controller.action_thresholds()
    except Exception as exc:  # noqa: BLE001 — the controller being down must not fail the run
        logger.warning("Threshold refresh skipped, controller unavailable: %s", exc)
        return False
    values: dict[str, float | None] = {
        "add_header_score": None,
        "quarantine_score": None,
        "reject_score": None,
        "greylist_score": None,
    }
    for item in thresholds:
        column = ACTION_COLUMNS.get(item.action)
        if column is not None:
            values[column] = item.value
    snapshot = await session.get(MetricThresholds, 1)
    if snapshot is None:
        snapshot = MetricThresholds(id=1)
    for column, value in values.items():
        setattr(snapshot, column, value)
    snapshot.updated_at = utcnow()
    session.add(snapshot)
    return True


async def maintain_state(
    session: AsyncSession,
    payload: dict[str, Any],
    *,
    controller: Any,
    settings: Settings,
) -> dict[str, Any]:
    """One ``signals.run`` pass: refresh the threshold snapshot, fold
    newly registered messages into sender trust, prune stale trust.

    The cursor (last processed message id) rides in the task payload,
    exactly like the log-ingestion offsets. Returns the new payload.
    """
    refreshed = await _refresh_thresholds(session, controller)

    cursor = int(payload.get("cursor", 0))
    messages = (
        await session.exec(
            select(Message)
            .where(Message.id > cursor)
            .order_by(Message.id)
            .limit(TRUST_BATCH)
        )
    ).all()

    # (domain, sender) → aggregated sightings in this batch. Timestamps
    # are normalized to aware UTC before comparing: the identity map
    # can hold naive (refreshed) and aware (in-memory) flavors mixed.
    aggregated: dict[tuple[int | None, str], dict[str, Any]] = {}
    for message in messages:
        if message.sender:
            when = as_aware(message.created_at)
            key = (message.domain_id, message.sender.lower())
            entry = aggregated.setdefault(
                key,
                {
                    "count": 0,
                    "first": when,
                    "last": when,
                    "domain": message.sender_domain,
                },
            )
            entry["count"] += 1
            entry["first"] = min(entry["first"], when)
            entry["last"] = max(entry["last"], when)
            if message.sender_domain:
                entry["domain"] = message.sender_domain

    for (domain_id, sender), entry in aggregated.items():
        row = (await session.exec(_trust_query(domain_id, sender))).first()
        if row is None:
            row = SenderTrust(
                domain_id=domain_id,
                sender=sender,
                sender_domain=entry["domain"],
                first_seen_at=entry["first"],
                last_seen_at=entry["last"],
                message_count=entry["count"],
            )
        else:
            row.last_seen_at = max(as_aware(row.last_seen_at), entry["last"])
            row.message_count += entry["count"]
            if entry["domain"]:
                row.sender_domain = entry["domain"]
        session.add(row)

    pruned = 0
    if settings.signals_trust_retention_days > 0:
        cutoff = utcnow() - timedelta(days=settings.signals_trust_retention_days)
        stale = (
            await session.exec(
                select(SenderTrust).where(SenderTrust.last_seen_at < cutoff)
            )
        ).all()
        for row in stale:
            await session.delete(row)
            pruned += 1

    if messages:
        cursor = messages[-1].id

    await session.commit()
    summary = {
        "trust_senders": len(aggregated),
        "trust_pruned": pruned,
        "thresholds_refreshed": refreshed,
    }
    logger.info("Signal state maintained: %s", summary)
    return {**payload, "cursor": cursor, "last_summary": summary}
