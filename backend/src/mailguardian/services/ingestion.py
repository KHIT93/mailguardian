"""Message ingestion: envelope + raw message + Rspamd result → database.

Everything the console shows originates here: the registered Message
row with its child records, and the stored EML file. Rspamd owns the
Verdict; the allow/block marks on a message come from the ``MG_ALLOW_*``
/ ``MG_BLOCK_*`` symbols its multimap rules insert (GLOSSARY: Verdict,
Allow/Block List).
"""

import logging
from pathlib import Path

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import (
    Domain,
    Message,
    MessageHeader,
    MessageRblReport,
    MessageReceivedHop,
    MessageScanReport,
    MessageSignal,
    MessageTransportEntry,
)
from mailguardian.parsers.received import parse_received_chain
from mailguardian.services import policy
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


async def delete_stored_message(
    session: AsyncSession, settings: Settings, message: Message
) -> None:
    """Remove one message with all its records and its stored EML.

    Children are deleted explicitly (the foreign keys carry no ON
    DELETE cascade); the stored file is unlinked when present. The
    caller commits the transaction.
    """
    for model in (
        MessageHeader,
        MessageReceivedHop,
        MessageRblReport,
        MessageScanReport,
        MessageSignal,
    ):
        rows = await session.exec(select(model).where(model.message_id == message.id))
        for row in rows.all():
            await session.delete(row)
    transport = await session.exec(
        select(MessageTransportEntry).where(MessageTransportEntry.message_id == message.id)
    )
    for entry in transport.all():
        await session.delete(entry)
    # Flush the child deletes before deleting the parent: without ORM
    # relationships SQLAlchemy cannot order the DELETEs itself, and
    # PostgreSQL rejects deleting a message still referenced by its
    # transport log rows.
    await session.flush()
    if message.stored_path:
        store_file_path(settings, message.stored_path).unlink(missing_ok=True)
    await session.delete(message)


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
    queue_id: str | None,
    node_id: int | None = None,
) -> Message:
    """Persist one registered message with all child records.

    Rspamd owns the Verdict (GLOSSARY): its action — already shaped by
    the live allow/block maps — is recorded as-is. The allow/block marks
    come from the multimap symbols in the scan result.
    """
    sender = strip_angle_brackets(sender)
    recipients = [strip_angle_brackets(r) or "" for r in recipients]

    verdict = result.verdict if result else "deliver"
    allow_listed, block_listed = policy.flags_from_result(result)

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
        # Rspamd's own conclusion, before any signal weight applies.
        rspamd_verdict=result.verdict if result else None,
        score=result.score if result else None,
        scanned=result is not None,
        allow_listed=allow_listed,
        block_listed=block_listed,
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

    # Parse the Received chain once at ingestion; the hops are stored in
    # chronological (origin-first) order for the relay-path view (#260).
    received_values = [
        value for name, value in headers if name.strip().lower() == "received"
    ]
    for position, hop in enumerate(parse_received_chain(received_values)):
        session.add(
            MessageReceivedHop(
                message_id=message.id,
                position=position,
                from_host=hop.from_host,
                rdns=hop.rdns,
                ip=hop.ip,
                is_public=hop.is_public,
                by_host=hop.by_host,
                timestamp=hop.timestamp,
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
