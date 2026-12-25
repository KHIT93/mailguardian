"""Signal Engine state: per-message signal results, sender trust and
the metric threshold snapshot (GLOSSARY: Signal, Signal Engine,
Quarantine Weight, Metric, Threshold).

Two cooperating halves (ROADMAP Phase 3):

- the ``signals.run`` scheduler job consumes message metadata from
  Postgres and maintains this state (trust rows, threshold snapshot);
- the milter consults it in-line at decision time, records one
  ``MessageSignal`` row per signal and applies the additive quarantine
  weight on top of Rspamd's verdict.
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class MessageSignal(SQLModel, table=True):
    """One signal's observation about one message: its name, score
    contribution and human-readable explanation (GLOSSARY: Signal)."""

    __tablename__ = "message_signals"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    message_id: int = Field(foreign_key="messages.id", index=True)
    name: str = Field(index=True)
    fired: bool = Field(default=False)
    score_contribution: float = Field(default=0.0)
    explanation: str | None = None
    evaluated_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )


class SenderTrust(SQLModel, table=True):
    """The per-domain sender history signals consult: when a sender was
    first and last seen for a receiving domain, how much mail it sent
    and what operators learned about it.

    No unique constraint on ``(domain_id, sender)``: NULL domain keys
    are distinct in both dialects, so the upsert logic in the signal
    service owns uniqueness.
    """

    __tablename__ = "sender_trust"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    # The receiving domain the trust applies to; NULL when the
    # recipient domain is not one of ours.
    domain_id: int | None = Field(default=None, foreign_key="domains.id", index=True)
    sender: str = Field(index=True)
    sender_domain: str | None = Field(default=None, index=True)
    first_seen_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
    last_seen_at: datetime = Field(
        default_factory=utcnow,
        index=True,
        sa_type=DateTime(timezone=True),
    )
    message_count: int = Field(default=0)
    # Operator learn feedback folded into trust (GLOSSARY: Learn).
    learned_spam: int = Field(default=0)
    learned_ham: int = Field(default=0)


class MetricThresholds(SQLModel, table=True):
    """The metric's action thresholds as the controller last reported
    them (GLOSSARY: Metric, Threshold) — the snapshot the milter reads
    to apply quarantine weight without a per-message controller call.

    One row (id 1), refreshed by the ``signals.run`` job; Domain Policy
    overrides win per domain before this fallback is consulted.
    """

    __tablename__ = "metric_thresholds"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    add_header_score: float | None = None
    quarantine_score: float | None = None
    reject_score: float | None = None
    greylist_score: float | None = None
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
