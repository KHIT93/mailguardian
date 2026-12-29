"""Notification endpoints (#262, #261, #264): the catalogue, transport
discovery, the test send and the delivery log.

The catalogue and opt-in policy live in
``services/notification_defs.py``; pending and delivered notifications
live in the outbox (``services/outbox.py``). This router exposes the
operator surface — which notification classes exist and may send,
which transports are usable right now, one button that proves the
configured one works, and the log of everything queued, sent, retried
or failed.
"""

from fastapi import APIRouter, HTTPException, Query, status
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.config import get_settings
from mailguardian.models import NotificationAttempt
from mailguardian.schemas.notification import (
    NotificationAttemptRead,
    NotificationClassRead,
    NotificationTestRequest,
    NotificationTestResult,
    TransportRead,
)
from mailguardian.services import notification_defs, notification_templates, outbound

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("/log")
async def list_notification_log(
    _admin: AdminUserDep,
    session: SessionDep,
    notification_class: str | None = None,
    recipient: str | None = None,
    attempt_status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[NotificationAttemptRead]:
    """The delivery log, newest first: class, recipient and status filters."""
    query = select(NotificationAttempt).order_by(
        NotificationAttempt.created_at.desc(),  # type: ignore[attr-defined]
        NotificationAttempt.id.desc(),  # type: ignore[attr-defined]
    )
    if notification_class is not None:
        query = query.where(NotificationAttempt.notification_class == notification_class)
    if recipient is not None:
        query = query.where(NotificationAttempt.recipient == recipient)
    if attempt_status is not None:
        query = query.where(NotificationAttempt.status == attempt_status)
    rows = await session.exec(query.offset(offset).limit(limit))
    return [
        NotificationAttemptRead(
            uuid=row.uuid,
            notification_class=row.notification_class,
            template_version=row.template_version,
            recipient=row.recipient,
            subject=row.subject,
            status=row.status,  # type: ignore[arg-type]
            attempts=row.attempts,
            last_error=row.last_error,
            dedupe_key=row.dedupe_key,
            created_at=row.created_at,
            sent_at=row.sent_at,
            next_attempt_at=row.next_attempt_at,
        )
        for row in rows.all()
    ]


@router.get("/classes")
async def list_notification_classes(_admin: AdminUserDep) -> list[NotificationClassRead]:
    """The notification catalogue with every class's current policy state."""
    settings = get_settings()
    return [
        NotificationClassRead(
            key=notification_class.key,
            title=notification_class.title,
            description=notification_class.description,
            recipient=notification_class.recipient,
            policy=notification_class.policy,
            enabled=notification_defs.class_enabled(notification_class, settings),
            default_enabled=notification_class.default_enabled,
            setting=notification_defs.setting_name(notification_class),
            status="active" if notification_class.implemented else "planned",
        )
        for notification_class in notification_defs.CATALOGUE
    ]


@router.get("/transports")
async def list_transports(_admin: AdminUserDep) -> list[TransportRead]:
    """Every outbound transport with its availability and reason."""
    settings = get_settings()
    return [
        TransportRead(name=info.name, available=info.available, reason=info.reason)
        for info in outbound.available_transports(settings)
    ]


@router.post("/test", status_code=status.HTTP_200_OK)
async def send_test_notification(
    payload: NotificationTestRequest,
    admin: AdminUserDep,
    session: SessionDep,
) -> NotificationTestResult:
    """Send one test notification through the configured transport.

    The attempt — success or failure — is audited, and the error (when
    there is one) is the transport's own reason, never a stack trace.
    """
    settings = get_settings()
    message = notification_templates.build_test_outbound(
        payload.recipient,
        settings,
        subject=payload.subject,
        text=payload.text,
    )
    transport = settings.notify_transport
    error: str | None = None
    try:
        transport = await outbound.send_notification(settings, message)
    except outbound.OutboundError as exc:
        error = str(exc)
    await log_action(
        session,
        action="notification.test",
        actor_id=admin.id,
        target_type="notification",
        target_id=payload.recipient,
        detail={"transport": transport, "status": "failed" if error else "sent", "error": error},
    )
    await session.commit()
    if error is not None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "delivery_failed", "message": error},
        )
    return NotificationTestResult(transport=transport, recipient=payload.recipient)
