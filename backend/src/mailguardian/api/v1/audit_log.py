"""Audit log endpoints (GLOSSARY: Audit Log)."""

from fastapi import APIRouter, Query
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.models import AuditLog
from mailguardian.schemas.audit import AuditLogRead

router = APIRouter(prefix="/audit-log", tags=["audit"])


@router.get("")
async def list_audit_log(
    _admin: AdminUserDep,
    session: SessionDep,
    action: str | None = None,
    actor_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[AuditLogRead]:
    """Browse the audit log, newest first, with basic filters."""
    query = (
        select(AuditLog)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())  # type: ignore[attr-defined]
        .limit(limit)
    )
    if action is not None:
        query = query.where(AuditLog.action == action)
    if actor_id is not None:
        query = query.where(AuditLog.actor_id == actor_id)
    entries = (await session.exec(query)).all()
    return [AuditLogRead.model_validate(e) for e in entries]
