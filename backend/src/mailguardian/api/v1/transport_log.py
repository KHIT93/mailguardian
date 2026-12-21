"""Transport Log endpoints (GLOSSARY: Transport Log).

The message detail view shows one message's relay attempts; this is
the admin-only interface to the *entire* processing log — including
entries that could never be correlated to a registered message.
"""

from datetime import datetime

from fastapi import APIRouter, Query
from sqlalchemy import func
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.models import Message, MessageTransportEntry
from mailguardian.schemas.message import TransportEntryRead, TransportPage

router = APIRouter(prefix="/transport-log", tags=["transport"])


@router.get("")
async def list_transport_log(
    _admin: AdminUserDep,
    session: SessionDep,
    queue_id: str | None = None,
    event: str | None = None,
    occurred_from: datetime | None = None,
    occurred_to: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> TransportPage:
    """Browse the full processing log, newest first."""
    query = (
        select(MessageTransportEntry, Message)
        .join(Message, Message.id == MessageTransportEntry.message_id, isouter=True)
        .order_by(  # type: ignore[attr-defined]
            MessageTransportEntry.occurred_at.desc(),
            MessageTransportEntry.id.desc(),
        )
    )
    count_query = select(func.count()).select_from(MessageTransportEntry)
    if queue_id is not None:
        query = query.where(MessageTransportEntry.postfix_queue_id == queue_id)
        count_query = count_query.where(
            MessageTransportEntry.postfix_queue_id == queue_id
        )
    if event is not None:
        query = query.where(MessageTransportEntry.event == event)
        count_query = count_query.where(MessageTransportEntry.event == event)
    if occurred_from is not None:
        query = query.where(MessageTransportEntry.occurred_at >= occurred_from)
        count_query = count_query.where(
            MessageTransportEntry.occurred_at >= occurred_from
        )
    if occurred_to is not None:
        query = query.where(MessageTransportEntry.occurred_at <= occurred_to)
        count_query = count_query.where(MessageTransportEntry.occurred_at <= occurred_to)

    total = (await session.exec(count_query)).one()
    rows = (await session.exec(query.offset(offset).limit(limit))).all()
    return TransportPage(
        items=[
            TransportEntryRead(
                postfix_queue_id=entry.postfix_queue_id,
                occurred_at=entry.occurred_at,
                event=entry.event,
                detail=entry.detail,
                message_uuid=message.uuid if message else None,
            )
            for entry, message in rows
        ],
        total=int(total),
        limit=limit,
        offset=offset,
    )
