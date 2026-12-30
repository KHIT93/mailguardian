"""Message API schemas (GLOSSARY: Message, Verdict, Scan Report).

Integer primary keys are internal; the uuid is the public handle.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

# MessageRead fields the model does not carry; the routes fill them.
_ROUTE_FILLED_FIELDS = ("stored", "client_country", "expires_at")


class MessageRead(BaseModel):
    """A registered message as shown in lists."""

    model_config = ConfigDict(from_attributes=True)

    uuid: uuid.UUID
    received_at: datetime
    created_at: datetime
    client_ip: str | None
    client_hostname: str | None
    sender: str | None
    sender_domain: str | None
    recipients: list[str]
    subject: str | None
    size: int
    verdict: str | None
    # What Rspamd itself concluded; the enforced verdict above may
    # differ when the Signal Engine added quarantine weight.
    rspamd_verdict: str | None
    score: float | None
    # The Signal Engine's additive adjustment (GLOSSARY: Quarantine
    # Weight); 0.0 when no signal fired.
    signal_weight: float
    scanned: bool
    allow_listed: bool
    block_listed: bool
    learned: str | None
    released_at: datetime | None
    postfix_queue_id: str | None
    stored: bool
    # Sender geography (#235): filled by the route from the local GeoIP
    # database; None whenever the feature is off or the IP is unknown.
    client_country: str | None = None
    # When this held message leaves quarantine (#268): created_at plus
    # the domain's effective retention. None for anything not held
    # (released, delivered) or kept forever (retention 0).
    expires_at: datetime | None = None

    @classmethod
    def from_message(cls, message) -> "MessageRead":  # noqa: ANN001
        data = {
            field: getattr(message, field)
            for field in cls.model_fields
            if field not in _ROUTE_FILLED_FIELDS
        }
        data["stored"] = message.stored_path is not None
        return cls(**data)


class MessageHeaderRead(BaseModel):
    """One captured header."""

    model_config = ConfigDict(from_attributes=True)

    position: int
    name: str
    value: str


class MessageScanReportRead(BaseModel):
    """One symbol result (GLOSSARY: Scan Report, Symbol)."""

    model_config = ConfigDict(from_attributes=True)

    engine: str
    symbol: str
    score: float
    description: str | None


class MessageRblRead(BaseModel):
    """One RBL lookup result."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    client_ip: str | None
    listed: bool
    response: str | None


class MessageSignalRead(BaseModel):
    """One signal's observation (GLOSSARY: Signal): name, score
    contribution and the human-readable explanation, as the panel
    renders it."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    fired: bool
    score_contribution: float
    explanation: str | None
    evaluated_at: datetime


class MessageTransportRead(BaseModel):
    """One relay attempt (GLOSSARY: Transport Log)."""

    model_config = ConfigDict(from_attributes=True)

    postfix_queue_id: str | None
    occurred_at: datetime
    event: str
    detail: str | None


class MessageReceivedHopRead(BaseModel):
    """One hop of the Received chain, ordered origin-first (#260).

    ``from_host`` is the sender's claimed HELO/rDNS name (unverified).
    ``is_public`` separates globally routable hops from internal ones;
    ``country`` is filled by the route from the local GeoIP database for
    public hops, so it is None while GeoIP is off. ``is_originating``
    marks the first public hop in origin-first order — a heuristic, not
    proof, since Received headers are unauthenticated and can be forged.
    """

    model_config = ConfigDict(from_attributes=True)

    position: int
    from_host: str | None
    rdns: str | None
    ip: str | None
    is_public: bool
    by_host: str | None
    timestamp: datetime | None
    country: str | None = None
    is_originating: bool = False


class TransportEntryRead(BaseModel):
    """One relay attempt in the full processing log, with its message
    handle when the entry is correlated."""

    postfix_queue_id: str | None
    occurred_at: datetime
    event: str
    detail: str | None
    message_uuid: uuid.UUID | None


class TransportPage(BaseModel):
    """One page of the processing log."""

    items: list[TransportEntryRead]
    total: int
    limit: int
    offset: int


class MessageDetail(BaseModel):
    """Everything about one message."""

    message: MessageRead
    headers: list[MessageHeaderRead]
    relay_path: list[MessageReceivedHopRead]
    originating_ip: str | None = None
    scan_reports: list[MessageScanReportRead]
    rbl_reports: list[MessageRblRead]
    signals: list[MessageSignalRead]
    transport_log: list[MessageTransportRead]


class MessagePage(BaseModel):
    """One page of messages."""

    items: list[MessageRead]
    total: int
    limit: int
    offset: int


class MessagePreview(BaseModel):
    """Sanitized body parts for safe display."""

    text: str | None
    html: str | None


class MessageBulkDeleteRequest(BaseModel):
    """The messages an operator wants gone, by public handle."""

    uuids: list[uuid.UUID]


class MessageBulkDeleteResult(BaseModel):
    """What a bulk delete actually removed."""

    deleted: list[uuid.UUID]
    missing: list[uuid.UUID]
