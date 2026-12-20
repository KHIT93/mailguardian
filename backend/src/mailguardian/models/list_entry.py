"""Allow/block list entries (GLOSSARY: Allow List / Block List)."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class ListEntry(SQLModel, table=True):
    """A sender, host or domain whose mail is exempt from blocking (allow)
    or always blocked (block), globally or scoped to one domain."""

    __tablename__ = "list_entries"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    kind: str = Field(index=True)  # "allow" | "block"
    entry_type: str = Field(index=True)  # "sender" | "host" | "domain"
    value: str = Field(index=True)
    domain_id: int | None = Field(
        default=None,
        foreign_key="domains.id",
        index=True,
    )
    note: str | None = None
    created_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
