"""Long-lived API tokens for the CLI and automation.

Tokens are bearer credentials like session tokens, but not tied to an
interactive sign-in: only the SHA-256 hash is stored, the plaintext is
shown once at creation, and the owner can revoke a token at any time.
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class ApiToken(SQLModel, table=True):
    """A long-lived bearer credential owned by one user."""

    __tablename__ = "api_tokens"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    name: str
    token_hash: str = Field(index=True, unique=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
    last_used_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
