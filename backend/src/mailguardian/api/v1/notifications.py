"""Notification endpoints (#262, #261): the catalogue, transport
discovery and the test send.

The catalogue and opt-in policy live in
``services/notification_defs.py``; this router exposes the operator
surface — which notification classes exist and may send, which
transports are usable right now, and one button that proves the
configured one works.
"""

from fastapi import APIRouter, HTTPException, status

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.config import get_settings
from mailguardian.schemas.notification import (
    NotificationClassRead,
    NotificationTestRequest,
    NotificationTestResult,
    TransportRead,
)
from mailguardian.services import notification_defs, notification_templates, outbound

router = APIRouter(prefix="/notifications", tags=["notifications"])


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
