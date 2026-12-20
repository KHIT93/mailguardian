"""Domains and domain membership."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime, UniqueConstraint
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class Domain(SQLModel, table=True):
    """A mail domain MailGuardian processes inbound/outbound mail for."""

    __tablename__ = "domains"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    name: str = Field(index=True, unique=True)
    outbound_enabled: bool = Field(default=False)
    # IPs allowed to relay outbound mail for this domain.
    allowed_outbound_ips: list[str] = Field(default_factory=list, sa_type=JSON)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"onupdate": utcnow},
    )


class UserDomain(SQLModel, table=True):
    """Assignment of a user to a domain, optionally as its administrator."""

    __tablename__ = "user_domain"
    __table_args__ = (UniqueConstraint("user_id", "domain_id"),)

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    domain_id: int = Field(foreign_key="domains.id", index=True)
    is_admin: bool = Field(default=False)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
