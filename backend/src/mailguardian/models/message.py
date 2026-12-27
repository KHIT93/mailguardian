"""Message model: registered mail and its child records.

Engine-agnostic from day one (GLOSSARY: Message, Scan Report, Transport Log,
Verdict, Quarantine). Phase 1's milter writes into these tables; every UI
view reads from them.
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class Message(SQLModel, table=True):
    """An email registered by MailGuardian, with envelope, headers and scan
    results captured."""

    __tablename__ = "messages"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    node_id: int | None = Field(default=None, foreign_key="nodes.id", index=True)
    # The receiving domain (one of ours) when known.
    domain_id: int | None = Field(default=None, foreign_key="domains.id", index=True)
    received_at: datetime = Field(
        default_factory=utcnow,
        index=True,
        sa_type=DateTime(timezone=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        index=True,
        sa_type=DateTime(timezone=True),
    )
    client_ip: str | None = None
    client_hostname: str | None = None
    sender: str | None = Field(default=None, index=True)
    sender_domain: str | None = Field(default=None, index=True)
    recipients: list[str] = Field(default_factory=list, sa_type=JSON)
    subject: str | None = None
    size: int = Field(default=0)
    # The enforced Verdict (reject | add_header | quarantine | deliver,
    # GLOSSARY: Verdict): Rspamd's own conclusion, adjusted additively
    # by the Signal Engine's quarantine weight. What Rspamd alone said
    # is preserved in rspamd_verdict.
    verdict: str | None = Field(default=None, index=True)
    rspamd_verdict: str | None = Field(default=None)
    score: float | None = None
    # The additive quarantine weight the Signal Engine applied
    # (GLOSSARY: Quarantine Weight); 0.0 when no signal fired.
    signal_weight: float = Field(
        default=0.0,
        sa_column_kwargs={"server_default": "0"},
    )
    scanned: bool = Field(default=False)
    allow_listed: bool = Field(default=False)
    block_listed: bool = Field(default=False)
    # Path of the stored EML file, relative to the message store root.
    stored_path: str | None = None
    # Marks from operator feedback: "spam" | "ham" (GLOSSARY: Learn)
    learned: str | None = None
    released_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    # Postfix queue id for Transport Log correlation.
    postfix_queue_id: str | None = Field(default=None, index=True)


class MessageHeader(SQLModel, table=True):
    """A captured header as a key-value pair, in original order."""

    __tablename__ = "message_headers"

    id: int | None = Field(default=None, primary_key=True)
    message_id: int = Field(foreign_key="messages.id", index=True)
    position: int = Field(default=0)
    name: str
    value: str


class MessageReceivedHop(SQLModel, table=True):
    """One parsed Received header hop, in origin-first relay order (#260).

    ``position`` counts from 0 at the earliest hop (the bottom of the raw
    Received headers) to the connecting hop nearest MailGuardian.
    ``from_host`` is the sender's claimed HELO/rDNS name — unverified —
    and ``is_public`` marks globally routable addresses versus internal
    hops. Country is not stored here: the API resolves it through the
    local GeoIP service at read time so toggling GeoIP works for old
    messages too.
    """

    __tablename__ = "message_received_hops"

    id: int | None = Field(default=None, primary_key=True)
    message_id: int = Field(foreign_key="messages.id", index=True)
    position: int = Field(default=0)
    from_host: str | None = None
    rdns: str | None = None
    ip: str | None = None
    is_public: bool = Field(default=False)
    by_host: str | None = None
    timestamp: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )


class MessageScanReport(SQLModel, table=True):
    """The persisted, engine-agnostic record of one symbol result from one
    scanning engine (GLOSSARY: Scan Report)."""

    __tablename__ = "message_scan_reports"

    id: int | None = Field(default=None, primary_key=True)
    message_id: int = Field(foreign_key="messages.id", index=True)
    engine: str = Field(default="rspamd", index=True)
    symbol: str = Field(index=True)
    score: float = 0.0
    description: str | None = None


class MessageRblReport(SQLModel, table=True):
    """The result of one RBL lookup for a message's connecting IP/domain."""

    __tablename__ = "message_rbl_reports"

    id: int | None = Field(default=None, primary_key=True)
    message_id: int = Field(foreign_key="messages.id", index=True)
    name: str = Field(index=True)
    client_ip: str | None = None
    listed: bool = Field(default=False)
    response: str | None = None


class MessageTransportEntry(SQLModel, table=True):
    """One Postfix relay attempt for a message (GLOSSARY: Transport Log).

    ``message_id`` is set when the entry can be correlated to a
    registered message via its Postfix queue id; otherwise the entry is
    kept for the admin-only full processing log.
    """

    __tablename__ = "message_transport_log"

    id: int | None = Field(default=None, primary_key=True)
    message_id: int | None = Field(
        default=None,
        foreign_key="messages.id",
        index=True,
    )
    postfix_queue_id: str | None = Field(default=None, index=True)
    occurred_at: datetime = Field(
        default_factory=utcnow,
        index=True,
        sa_type=DateTime(timezone=True),
    )
    event: str
    detail: str | None = None
