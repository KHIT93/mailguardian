"""Audit log: the record of security-relevant actions (GLOSSARY: Audit Log)."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class AuditLog(SQLModel, table=True):
    """One security-relevant action: releases, learns, policy changes, sign-ins."""

    __tablename__ = "audit_log"

    id: int | None = Field(default=None, primary_key=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        index=True,
        sa_type=DateTime(timezone=True),
    )
    actor_id: int | None = Field(default=None, foreign_key="users.id", index=True)
    action: str = Field(index=True)
    target_type: str | None = None
    target_id: str | None = None
    detail: dict[str, Any] | None = Field(default=None, sa_type=JSON)
    ip: str | None = None
