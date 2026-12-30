"""Node model: a host participating in the mail-gateway fleet."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class Node(SQLModel, table=True):
    """A server in the MailGuardian deployment (primary or agent)."""

    __tablename__ = "nodes"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    hostname: str = Field(index=True, unique=True)
    kind: str = Field(default="primary")  # "primary" | "agent"
    version: str | None = None
    address: str | None = None
    enabled: bool = Field(default=True)
    # Fleet state (#240): the node.heartbeat task writes the node's own
    # snapshot here — services, queue, disk, load — and stamps
    # last_seen_at. The primary's fleet.checks task watches the stamp
    # and raises the node.offline notice when it goes silent.
    last_seen_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    last_report: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    # Set by the primary's fleet.checks task: the node's stamp went
    # silent past the grace period (#240). Recovery clears it.
    offline: bool = Field(default=False)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"onupdate": utcnow},
    )
