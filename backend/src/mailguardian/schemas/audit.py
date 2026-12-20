"""Audit log API schemas (GLOSSARY: Audit Log)."""

import datetime
import uuid
from typing import Any

from pydantic import BaseModel


class AuditLogRead(BaseModel):
    """One audit-log entry."""

    created_at: datetime.datetime
    actor_uuid: uuid.UUID | None
    action: str
    target_type: str | None
    target_id: str | None
    detail: dict[str, Any] | None
    ip: str | None
