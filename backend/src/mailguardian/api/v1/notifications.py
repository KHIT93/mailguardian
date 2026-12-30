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

from datetime import timedelta

from fastapi import APIRouter, HTTPException, Query, status
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, CurrentUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.config import get_settings
from mailguardian.models import NotificationAttempt, SystemAlertState, User
from mailguardian.schemas.notification import (
    AlertSnoozeRequest,
    AlertStateRead,
    DigestTestRequest,
    DigestTestResult,
    NotificationAttemptRead,
    NotificationClassRead,
    NotificationTestRequest,
    NotificationTestResult,
    TransportRead,
)
from mailguardian.services import (
    alert_engine,
    digest,
    notification_defs,
    notification_templates,
    outbound,
)
from mailguardian.utils import utcnow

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


async def _alert_state_or_404(
    session: SessionDep, check: str
) -> SystemAlertState:
    if check not in alert_engine.CHECKS:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "unknown_check", "message": f"Unknown check: {check}"},
        )
    row = (
        await session.exec(
            select(SystemAlertState).where(SystemAlertState.check == check)
        )
    ).first()
    if row is None:
        row = SystemAlertState(check=check)
        session.add(row)
        await session.flush()
    return row


@router.get("/alerts")
async def list_alert_states(
    _admin: AdminUserDep, session: SessionDep
) -> list[AlertStateRead]:
    """Every system check's alert state (#267): live, quiet or snoozed."""
    rows = (
        await session.exec(select(SystemAlertState).order_by(SystemAlertState.check))
    ).all()
    by_check = {row.check: row for row in rows}
    return [
        AlertStateRead(
            check=check.key,
            title=check.title,
            impact=check.impact,
            state=by_check[check.key].state if check.key in by_check else "ok",
            first_failed_at=by_check[check.key].first_failed_at
            if check.key in by_check
            else None,
            last_checked_at=by_check[check.key].last_checked_at
            if check.key in by_check
            else None,
            last_notified_at=by_check[check.key].last_notified_at
            if check.key in by_check
            else None,
            acknowledged=by_check[check.key].acked_at is not None
            if check.key in by_check
            else False,
            snoozed_until=by_check[check.key].snoozed_until
            if check.key in by_check
            else None,
        )
        for check in alert_engine.CHECKS.values()
    ]


@router.post("/alerts/{check}/ack", status_code=status.HTTP_204_NO_CONTENT)
async def acknowledge_alert(
    check: str, admin: AdminUserDep, session: SessionDep
) -> None:
    """Stop reminders for this episode; a recovery still notifies (#267)."""
    row = await _alert_state_or_404(session, check)
    row.acked_at = utcnow()
    session.add(row)
    await log_action(
        session,
        action="alert.ack",
        actor_id=admin.id,
        target_type="system_check",
        target_id=check,
    )
    await session.commit()


@router.post("/alerts/{check}/unack", status_code=status.HTTP_204_NO_CONTENT)
async def unacknowledge_alert(
    check: str, admin: AdminUserDep, session: SessionDep
) -> None:
    """Resume reminders for an acknowledged episode."""
    row = await _alert_state_or_404(session, check)
    row.acked_at = None
    session.add(row)
    await log_action(
        session,
        action="alert.unack",
        actor_id=admin.id,
        target_type="system_check",
        target_id=check,
    )
    await session.commit()


@router.post("/alerts/{check}/snooze", status_code=status.HTTP_204_NO_CONTENT)
async def snooze_alert(
    check: str,
    payload: AlertSnoozeRequest,
    admin: AdminUserDep,
    session: SessionDep,
) -> None:
    """Pause this check's reminders until a deadline."""
    row = await _alert_state_or_404(session, check)
    row.snoozed_until = utcnow() + timedelta(minutes=payload.minutes)
    session.add(row)
    await log_action(
        session,
        action="alert.snooze",
        actor_id=admin.id,
        target_type="system_check",
        target_id=check,
        detail={"minutes": payload.minutes},
    )
    await session.commit()


@router.post("/digest/test")
async def send_test_digest(
    admin_or_user: CurrentUserDep,
    session: SessionDep,
    payload: DigestTestRequest | None = None,
) -> DigestTestResult:
    """Send one user's quarantine digest right now (#269).

    The caller tests their own; an administrator may name any user.
    The shape is the real one — the user's metadata level, their held
    mail, the retention countdown — and the digest:test thread never
    counts as their last digest, so a due one still comes.
    """
    settings = get_settings()
    if not settings.notify_digest_enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "digest_disabled",
                "message": (
                    "The quarantine digest is off: set "
                    "MG_NOTIFY_DIGEST_ENABLED=true and reload the backend"
                ),
            },
        )
    target = admin_or_user
    if payload is not None and payload.user_uuid is not None:
        if not admin_or_user.is_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only administrators may test another user's digest",
            )
        target = (
            await session.exec(
                select(User).where(User.uuid == payload.user_uuid)
            )
        ).first()
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
            )
    attempts, held = await digest.send_test_digest(
        session, settings, user=target
    )
    await log_action(
        session,
        action="notification.digest_test",
        actor_id=admin_or_user.id,
        target_type="user",
        target_id=target.uuid,
        detail={"recipient": target.email, "held": held},
    )
    await session.commit()
    return DigestTestResult(recipient=target.email, held=held)
