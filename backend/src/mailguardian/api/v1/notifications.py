"""Notification endpoints (#262): transport discovery and the test send.

The catalogue and opt-in policy live in #261; this router exposes the
delivery layer's small operator surface — which transports are usable
right now, and one button that proves the configured one works.
"""

from fastapi import APIRouter, HTTPException, status

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.config import get_settings
from mailguardian.schemas.notification import (
    NotificationTestRequest,
    NotificationTestResult,
    TransportRead,
)
from mailguardian.services import outbound

router = APIRouter(prefix="/notifications", tags=["notifications"])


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
    message = outbound.build_test_message(
        payload.recipient,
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
