"""Message ingestion: envelope + raw message + Rspamd result → database.

Everything the console shows originates here: the registered Message
row with its child records, and the stored EML file.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import (
    Domain,
    ListEntry,
    Message,
    MessageHeader,
    MessageRblReport,
    MessageScanReport,
)
from mailguardian.services.rspamd import RspamdCheckResult
from mailguardian.utils import utcnow

logger = logging.getLogger(__name__)


def address_domain(address: str | None) -> str | None:
    """The domain part of an email address, lowercased."""
    if not address or "@" not in address:
        return None
    return address.rsplit("@", 1)[1].strip().lower()


def strip_angle_brackets(address: str | None) -> str | None:
    """Normalize ``<user@example.org>`` to ``user@example.org``."""
    if address is None:
        return None
    address = address.strip()
    if address.startswith("<") and address.endswith(">"):
        address = address[1:-1]
    return address or None


@dataclass
class PolicyDecision:
    """The allow/block list outcome for one message (GLOSSARY lists)."""

    allow_listed: bool = False
    block_listed: bool = False


async def evaluate_policy(
    session: AsyncSession,
    *,
    sender: str | None,
    client_ip: str | None,
    client_hostname: str | None,
    domain_id: int | None,
) -> PolicyDecision:
    """Check the allow/block lists; block beats allow."""
    candidates: list[tuple[str, str]] = []
    sender = strip_angle_brackets(sender)
    if sender:
        candidates.append(("sender", sender.lower()))
    sender_domain = address_domain(sender)
    if sender_domain:
        candidates.append(("domain", sender_domain))
    for host_value in (client_ip, client_hostname):
        if host_value:
            candidates.append(("host", host_value.lower()))

    allow_listed = False
    for entry_type, value in candidates:
        query = (
            select(ListEntry)
            .where(ListEntry.entry_type == entry_type)
            .where(ListEntry.value == value)
            .where(
                (ListEntry.domain_id.is_(None)) | (ListEntry.domain_id == domain_id)
            )
        )
        entries = (await session.exec(query)).all()
        if any(entry.kind == "block" for entry in entries):
            return PolicyDecision(allow_listed=False, block_listed=True)
        if any(entry.kind == "allow" for entry in entries):
            allow_listed = True
    return PolicyDecision(allow_listed=allow_listed, block_listed=False)


async def find_domain_id(
    session: AsyncSession, recipients: list[str]
) -> int | None:
    """The first recipient domain that MailGuardian processes."""
    names = {address_domain(r) for r in recipients}
    names.discard(None)
    if not names:
        return None
    query = select(Domain).where(Domain.name.in_(list(names)))  # type: ignore[attr-defined]
    domain = (await session.exec(query)).first()
    return domain.id if domain else None


def store_file_path(settings: Settings, stored_path: str) -> Path:
    """Absolute path of a stored message file."""
    return Path(settings.message_store_dir) / stored_path


def _relative_store_path(message_uuid: str) -> str:
    now = utcnow()
    return f"{now.year}/{now.month:02d}/{message_uuid}.eml"


def store_raw_message(settings: Settings, message_uuid: str, raw: bytes) -> str:
    """Write the raw EML under the store root; returns the relative path."""
    relative = _relative_store_path(message_uuid)
    path = Path(settings.message_store_dir) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return relative


async def register_message(
    session: AsyncSession,
    *,
    settings: Settings,
    sender: str | None,
    recipients: list[str],
    client_ip: str | None,
    client_hostname: str | None,
    headers: list[tuple[str, str]],
    raw: bytes,
    result: RspamdCheckResult | None,
    policy: PolicyDecision,
    queue_id: str | None,
    node_id: int | None = None,
) -> Message:
    """Persist one registered message with all child records.

    Enforces list policy over the Rspamd verdict (GLOSSARY: Verdict):
    a block-listed sender is rejected, an allow-listed one delivered.
    """
    sender = strip_angle_brackets(sender)
    recipients = [strip_angle_brackets(r) or "" for r in recipients]

    if policy.block_listed:
        verdict = "reject"
    elif policy.allow_listed:
        verdict = "deliver"
    else:
        verdict = result.verdict if result else "deliver"

    subject = next(
        (value for name, value in headers if name.lower() == "subject"), None
    )
    domain_id = await find_domain_id(session, recipients)

    message = Message(
        node_id=node_id,
        domain_id=domain_id,
        client_ip=client_ip,
        client_hostname=client_hostname,
        sender=sender,
        sender_domain=address_domain(sender),
        recipients=recipients,
        subject=subject,
        size=len(raw),
        verdict=verdict,
        score=result.score if result else None,
        scanned=result is not None,
        allow_listed=policy.allow_listed,
        block_listed=policy.block_listed,
        postfix_queue_id=queue_id,
    )
    session.add(message)
    await session.flush()

    for position, (name, value) in enumerate(headers):
        session.add(
            MessageHeader(
                message_id=message.id, position=position, name=name, value=value
            )
        )

    if result is not None:
        for symbol_name, symbol in result.symbols.items():
            session.add(
                MessageScanReport(
                    message_id=message.id,
                    engine="rspamd",
                    symbol=symbol_name,
                    score=symbol.score,
                    description=symbol.description,
                )
            )
        for symbol_name, symbol in result.rbl_symbols.items():
            session.add(
                MessageRblReport(
                    message_id=message.id,
                    name=symbol_name,
                    client_ip=client_ip,
                    listed=True,
                    response="; ".join(symbol.options) or None,
                )
            )

    if settings.store_messages or verdict == "quarantine":
        message.stored_path = store_raw_message(settings, str(message.uuid), raw)
        session.add(message)

    await session.commit()
    await session.refresh(message)
    logger.info(
        "Registered message %s: verdict=%s score=%s sender=%s",
        message.uuid,
        verdict,
        message.score,
        sender,
    )
    return message
