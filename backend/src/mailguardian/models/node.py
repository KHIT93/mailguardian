"""Node model: a host participating in the mail-gateway fleet."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    """Return the current timezone-aware UTC time."""
    return datetime.now(UTC)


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
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"onupdate": utcnow},
    )
