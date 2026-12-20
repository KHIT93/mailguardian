"""Audit log endpoints (GLOSSARY: Audit Log)."""

import uuid as uuidlib

from fastapi import APIRouter, Query
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.models import AuditLog, User
from mailguardian.schemas.audit import AuditLogRead

router = APIRouter(prefix="/audit-log", tags=["audit"])


@router.get("")
async def list_audit_log(
    _admin: AdminUserDep,
    session: SessionDep,
    action: str | None = None,
    actor_uuid: uuidlib.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[AuditLogRead]:
    """Browse the audit log, newest first, with basic filters."""
    query = (
        select(AuditLog, User)
        .join(User, User.id == AuditLog.actor_id, isouter=True)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())  # type: ignore[attr-defined]
        .limit(limit)
    )
    if action is not None:
        query = query.where(AuditLog.action == action)
    if actor_uuid is not None:
        query = query.where(User.uuid == actor_uuid)
    rows = await session.exec(query)
    return [
        AuditLogRead(
            created_at=entry.created_at,
            actor_uuid=actor.uuid if actor else None,
            action=entry.action,
            target_type=entry.target_type,
            target_id=entry.target_id,
            detail=entry.detail,
            ip=entry.ip,
        )
        for entry, actor in rows.all()
    ]
