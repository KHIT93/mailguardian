"""Message endpoints: browsing, previewing and acting on registered mail."""

import email
import email.policy
import uuid as uuidlib
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import FileResponse
from lxml_html_clean import Cleaner
from sqlalchemy import Text, cast, func, or_
from sqlmodel import select

from mailguardian.api.deps import (
    CurrentUserDep,
    DomainScope,
    DomainScopeDep,
    GeoIPDep,
    RspamdClientDep,
    RspamdControllerDep,
    SessionDep,
)
from mailguardian.audit import log_action
from mailguardian.config import get_settings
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
from mailguardian.schemas.message import (
    MessageBulkDeleteRequest,
    MessageBulkDeleteResult,
    MessageDetail,
    MessageHeaderRead,
    MessagePage,
    MessagePreview,
    MessageRblRead,
    MessageRead,
    MessageReceivedHopRead,
    MessageScanReportRead,
    MessageSignalRead,
    MessageTransportRead,
)
from mailguardian.services import delivery, ingestion, retention, signals
from mailguardian.utils import utcnow

router = APIRouter(prefix="/messages", tags=["messages"])


def _with_country(geoip: GeoIPDep, item: MessageRead) -> MessageRead:
    """Fill one item's sender geography from the local GeoIP database.

    A microsecond mmap read; absent databases leave the field None and
    the console simply shows no country (#235).
    """
    item.client_country = geoip.country(item.client_ip)
    return item


def _relay_path(
    geoip: GeoIPDep, hops: list[MessageReceivedHop]
) -> tuple[list[MessageReceivedHopRead], str | None]:
    """Build the relay path, resolving public hops through local GeoIP.

    Hops are already stored origin-first. The originating IP is the first
    public hop in that order (#260) — a heuristic, because Received
    headers on the sender's side are unauthenticated and can be forged.
    Country is looked up at request time so toggling GeoIP also applies
    to messages registered earlier.
    """
    items: list[MessageReceivedHopRead] = []
    originating_ip: str | None = None
    for hop in hops:
        item = MessageReceivedHopRead.model_validate(hop)
        if hop.is_public and hop.ip:
            item.country = geoip.country(hop.ip)
            if originating_ip is None:
                originating_ip = hop.ip
                item.is_originating = True
        items.append(item)
    return items, originating_ip

_HTML_CLEANER = Cleaner(
    scripts=True,
    javascript=True,
    links=True,
    add_nofollow=True,
    page_structure=False,
    safe_attrs_only=False,
)


async def _get_message_or_404(
    session: SessionDep, message_uuid: uuidlib.UUID, scope: DomainScope
) -> Message:
    message = (
        await session.exec(select(Message).where(Message.uuid == message_uuid))
    ).first()
    if message is None or not scope.allows(message.domain_id):
        # Out-of-scope messages read exactly like missing ones: the
        # handle space stays opaque to non-members.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Message not found"
        )
    return message


def _stored_file(message: Message) -> Path:
    if message.stored_path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This message was not stored",
        )
    path = ingestion.store_file_path(get_settings(), message.stored_path)
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The stored message file is missing",
        )
    return path


def _search_condition(search: str):
    like = f"%{search.lower()}%"
    return or_(
        func.lower(Message.sender).like(like),
        func.lower(Message.subject).like(like),
        # Recipients ride in a JSON column; the textual cast keeps the
        # match dialect-neutral (TEXT casts work on SQLite and PostgreSQL).
        func.lower(cast(Message.recipients, Text)).like(like),
        func.lower(Message.postfix_queue_id).like(like),
    )


@router.get("")
async def list_messages(
    scope: DomainScopeDep,
    session: SessionDep,
    geoip: GeoIPDep,
    verdict: str | None = None,
    domain_uuid: uuidlib.UUID | None = None,
    search: str | None = None,
    received_from: datetime | None = None,
    received_to: datetime | None = None,
    released: bool | None = None,
    sort: str = Query(default="received_at", pattern="^(received_at|score)$"),
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> MessagePage:
    """Browse registered messages.

    Global admins see everything; members see their domains' mail.
    Server-side sorting by received time or score (unscanned last).
    """
    sort_column = Message.received_at if sort == "received_at" else Message.score
    direction = sort_column.desc() if order == "desc" else sort_column.asc()
    query = select(Message).order_by(  # type: ignore[attr-defined]
        direction.nulls_last(), Message.id.desc()
    )
    count_query = select(func.count()).select_from(Message)
    domain_id: int | None = None
    if domain_uuid is not None:
        domain = (
            await session.exec(select(Domain).where(Domain.uuid == domain_uuid))
        ).first()
        if domain is None or not scope.allows(domain.id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found"
            )
        domain_id = domain.id
    if not scope.unrestricted:
        # Members browse their domains only; without membership the page
        # is simply empty rather than forbidden.
        if not scope.member_ids:
            return MessagePage(items=[], total=0, limit=limit, offset=offset)
        condition = Message.domain_id.in_(scope.member_ids)
        query = query.where(condition)
        count_query = count_query.where(condition)
    if verdict is not None:
        query = query.where(Message.verdict == verdict)
        count_query = count_query.where(Message.verdict == verdict)
    if domain_id is not None:
        query = query.where(Message.domain_id == domain_id)
        count_query = count_query.where(Message.domain_id == domain_id)
    if search:
        condition = _search_condition(search)
        query = query.where(condition)
        count_query = count_query.where(condition)
    if received_from is not None:
        query = query.where(Message.received_at >= received_from)
        count_query = count_query.where(Message.received_at >= received_from)
    if received_to is not None:
        query = query.where(Message.received_at <= received_to)
        count_query = count_query.where(Message.received_at <= received_to)
    if released is not None:
        condition = (
            Message.released_at.is_not(None)
            if released
            else Message.released_at.is_(None)
        )
        query = query.where(condition)
        count_query = count_query.where(condition)

    total = (await session.exec(count_query)).one()
    messages = (await session.exec(query.offset(offset).limit(limit))).all()
    items = [_with_country(geoip, MessageRead.from_message(m)) for m in messages]
    # How long each held message has left, under the live retention (#268).
    expiries = await retention.expires_at_for(session, list(messages))
    for read, message in zip(items, messages, strict=True):
        read.expires_at = expiries.get(message.id)
    return MessagePage(
        items=items,
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get("/{message_uuid}")
async def get_message(
    message_uuid: uuidlib.UUID, scope: DomainScopeDep, session: SessionDep,
    geoip: GeoIPDep,
) -> MessageDetail:
    """Everything about one message."""
    message = await _get_message_or_404(session, message_uuid, scope)
    headers = (
        await session.exec(
            select(MessageHeader)
            .where(MessageHeader.message_id == message.id)
            .order_by(MessageHeader.position)
        )
    ).all()
    hops = (
        await session.exec(
            select(MessageReceivedHop)
            .where(MessageReceivedHop.message_id == message.id)
            .order_by(MessageReceivedHop.position)
        )
    ).all()
    relay_path, originating_ip = _relay_path(geoip, list(hops))
    scan_reports = (
        await session.exec(
            select(MessageScanReport)
            .where(MessageScanReport.message_id == message.id)
            .order_by(MessageScanReport.score.desc())  # type: ignore[attr-defined]
        )
    ).all()
    rbl_reports = (
        await session.exec(
            select(MessageRblReport).where(MessageRblReport.message_id == message.id)
        )
    ).all()
    transport = (
        await session.exec(
            select(MessageTransportEntry)
            .where(MessageTransportEntry.message_id == message.id)
            .order_by(MessageTransportEntry.occurred_at)
        )
    ).all()
    signal_rows = (
        await session.exec(
            select(MessageSignal)
            .where(MessageSignal.message_id == message.id)
            .order_by(MessageSignal.evaluated_at, MessageSignal.name)
        )
    ).all()
    read = _with_country(geoip, MessageRead.from_message(message))
    expiry = await retention.expires_at_for(session, [message])
    read.expires_at = expiry.get(message.id)
    return MessageDetail(
        message=read,
        headers=[MessageHeaderRead.model_validate(h) for h in headers],
        relay_path=relay_path,
        originating_ip=originating_ip,
        scan_reports=[MessageScanReportRead.model_validate(r) for r in scan_reports],
        rbl_reports=[MessageRblRead.model_validate(r) for r in rbl_reports],
        signals=[MessageSignalRead.model_validate(s) for s in signal_rows],
        transport_log=[MessageTransportRead.model_validate(t) for t in transport],
    )


@router.get("/{message_uuid}/download")
async def download_message(
    message_uuid: uuidlib.UUID, scope: DomainScopeDep, session: SessionDep
) -> FileResponse:
    """Download the stored EML (GLOSSARY: download as EML)."""
    message = await _get_message_or_404(session, message_uuid, scope)
    path = _stored_file(message)
    return FileResponse(
        path,
        media_type="message/rfc822",
        filename=f"{message.uuid}.eml",
    )


@router.get("/{message_uuid}/preview")
async def preview_message(
    message_uuid: uuidlib.UUID, scope: DomainScopeDep, session: SessionDep
) -> MessagePreview:
    """Sanitized body parts for safe display (no scripts, no events)."""
    message = await _get_message_or_404(session, message_uuid, scope)
    path = _stored_file(message)
    parsed = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    text: str | None = None
    html: str | None = None
    for part in parsed.walk():
        content_type = part.get_content_type()
        if content_type == "text/plain" and text is None:
            try:
                text = part.get_content()
            except Exception:  # noqa: BLE001 — decode errors must not 500
                text = None
        elif content_type == "text/html" and html is None:
            try:
                html = _HTML_CLEANER.clean_html(part.get_content())
            except Exception:  # noqa: BLE001
                html = None
    return MessagePreview(text=text, html=html)


async def _learn_as(
    message: Message,
    session: SessionDep,
    actor_id: int,
    *,
    learned: str,
    learn_call,  # noqa: ANN001
) -> MessageRead:
    path = _stored_file(message)
    raw = path.read_bytes()
    learned_ok = await learn_call(
        raw,
        sender=message.sender,
        recipients=list(message.recipients),
        client_ip=message.client_ip,
    )
    if not learned_ok:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Rspamd rejected the learn request",
        )
    message.learned = learned
    session.add(message)
    # The learn teaches two teachers: Rspamd's Bayes classifier (above)
    # and the Signal Engine's trust DB (#238) — a false negative from a
    # trusted sender becomes visible in the signals.
    await signals.record_learn(session, message=message, learned=learned)
    await log_action(
        session,
        action=f"message.learned_{learned}",
        actor_id=actor_id,
        target_type="message",
        target_id=message.uuid,
    )
    await session.commit()
    await session.refresh(message)
    return MessageRead.from_message(message)


@router.post("/{message_uuid}/mark-spam")
async def mark_spam(
    message_uuid: uuidlib.UUID,
    actor: CurrentUserDep,
    scope: DomainScopeDep,
    session: SessionDep,
    rspamd: RspamdControllerDep,
) -> MessageRead:
    """Mark a False Negative as spam (GLOSSARY: Learn).

    The learn endpoints are controller commands, so the call goes to
    the controller worker.
    """
    message = await _get_message_or_404(session, message_uuid, scope)
    return await _learn_as(
        message,
        session,
        actor.id,
        learned="spam",
        learn_call=rspamd.learn_spam,
    )


@router.post("/{message_uuid}/mark-ham")
async def mark_ham(
    message_uuid: uuidlib.UUID,
    actor: CurrentUserDep,
    scope: DomainScopeDep,
    session: SessionDep,
    rspamd: RspamdControllerDep,
) -> MessageRead:
    """Mark a False Positive as ham (GLOSSARY: Learn)."""
    message = await _get_message_or_404(session, message_uuid, scope)
    return await _learn_as(
        message,
        session,
        actor.id,
        learned="ham",
        learn_call=rspamd.learn_ham,
    )


@router.post("/{message_uuid}/release")
async def release_message(
    message_uuid: uuidlib.UUID,
    actor: CurrentUserDep,
    scope: DomainScopeDep,
    session: SessionDep,
    rspamd: RspamdClientDep,
) -> MessageRead:
    """Release a quarantined message: re-scan, then deliver (GLOSSARY: Release)."""
    message = await _get_message_or_404(session, message_uuid, scope)
    if message.verdict != "quarantine":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only quarantined messages can be released",
        )
    path = _stored_file(message)
    raw = path.read_bytes()

    rescan = await rspamd.check_v2(
        raw,
        sender=message.sender,
        recipients=list(message.recipients),
        client_ip=message.client_ip,
        queue_id=message.postfix_queue_id,
    )
    settings = get_settings()
    injected = await delivery.requeue(
        raw,
        sender=message.sender,
        recipients=list(message.recipients),
        sendmail_path=settings.sendmail_path,
    )
    if not injected:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Postfix did not accept the released message",
        )
    message.released_at = utcnow()
    session.add(message)
    session.add(
        MessageTransportEntry(
            message_id=message.id,
            postfix_queue_id=message.postfix_queue_id,
            event="released",
            detail=(
                f"re-scan action={rescan.action} "
                f"score={rescan.score}/{rescan.required_score}"
            ),
        )
    )
    await log_action(
        session,
        action="message.released",
        actor_id=actor.id,
        target_type="message",
        target_id=message.uuid,
        detail={
            "rescan_action": rescan.action,
            "rescan_score": rescan.score,
            "recipients": list(message.recipients),
        },
    )
    await session.commit()
    await session.refresh(message)
    return MessageRead.from_message(message)


@router.post("/bulk-delete")
async def bulk_delete_messages(
    payload: MessageBulkDeleteRequest,
    actor: CurrentUserDep,
    scope: DomainScopeDep,
    session: SessionDep,
) -> MessageBulkDeleteResult:
    """Remove messages with all their records and stored EML files.

    One audit entry records the whole operator action; the per-message
    outcome rides in its detail. Messages outside the caller's scope
    count as missing — invisible handles stay invisible.
    """
    settings = get_settings()
    deleted: list[uuidlib.UUID] = []
    missing: list[uuidlib.UUID] = []
    for message_uuid in payload.uuids:
        message = (
            await session.exec(select(Message).where(Message.uuid == message_uuid))
        ).first()
        if message is None or not scope.allows(message.domain_id):
            missing.append(message_uuid)
            continue
        await ingestion.delete_stored_message(session, settings, message)
        deleted.append(message_uuid)
    await log_action(
        session,
        action="message.bulk_deleted",
        actor_id=actor.id,
        target_type="message",
        target_id=f"{len(deleted)} messages",
        detail={"deleted": [str(u) for u in deleted], "missing": len(missing)},
    )
    await session.commit()
    return MessageBulkDeleteResult(deleted=deleted, missing=missing)


@router.post("/{message_uuid}/resend")
async def resend_message(
    message_uuid: uuidlib.UUID,
    actor: CurrentUserDep,
    scope: DomainScopeDep,
    session: SessionDep,
) -> MessageRead:
    """Resend a stored message that never delivered (GLOSSARY: Resend)."""
    message = await _get_message_or_404(session, message_uuid, scope)
    path = _stored_file(message)
    raw = path.read_bytes()
    settings = get_settings()
    injected = await delivery.requeue(
        raw,
        sender=message.sender,
        recipients=list(message.recipients),
        sendmail_path=settings.sendmail_path,
    )
    if not injected:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Postfix did not accept the message for resending",
        )
    session.add(
        MessageTransportEntry(
            message_id=message.id,
            postfix_queue_id=message.postfix_queue_id,
            event="resent",
            detail="re-injected without re-scan",
        )
    )
    await log_action(
        session,
        action="message.resent",
        actor_id=actor.id,
        target_type="message",
        target_id=message.uuid,
        detail={"recipients": list(message.recipients)},
    )
    await session.commit()
    await session.refresh(message)
    return MessageRead.from_message(message)
