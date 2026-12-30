"""Users, sessions, recovery codes and WebAuthn credentials."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class User(SQLModel, table=True):
    """A person with an account: an admin, or a user of one or more domains."""

    __tablename__ = "users"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    email: str = Field(index=True, unique=True)
    name: str | None = None
    # None means password sign-in is unavailable (passkey-only accounts).
    password_hash: str | None = None
    is_admin: bool = Field(default=False)
    is_active: bool = Field(default=True)
    totp_secret: str | None = None
    totp_enabled: bool = Field(default=False)
    # Digest preferences (#269): frequency "daily" | "weekly" | "off",
    # metadata level "full" | "sender" | "counts"; None inherits the
    # domain's (or the instance's) frequency and the full detail level.
    digest_frequency: str | None = None
    digest_metadata_level: str | None = None
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"onupdate": utcnow},
    )


class UserSession(SQLModel, table=True):
    """A token-based sign-in session (GLOSSARY: sessions, token-based)."""

    __tablename__ = "sessions"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    token_hash: str = Field(index=True, unique=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))
    last_used_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    revoked_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    ip: str | None = None
    user_agent: str | None = None


class RecoveryCode(SQLModel, table=True):
    """A single-use code that restores access when TOTP is unavailable."""

    __tablename__ = "recovery_codes"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    code_hash: str = Field(index=True)
    used_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )


class WebauthnCredential(SQLModel, table=True):
    """A registered passkey (GLOSSARY: passkeys)."""

    __tablename__ = "webauthn_credentials"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    credential_id: bytes = Field(index=True, unique=True)
    public_key: bytes
    sign_count: int = 0
    transports: list[str] = Field(default_factory=list, sa_type=JSON)
    label: str | None = None
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
    last_used_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )


class WebauthnChallenge(SQLModel, table=True):
    """A short-lived WebAuthn challenge for an in-flight ceremony."""

    __tablename__ = "webauthn_challenges"

    id: int | None = Field(default=None, primary_key=True)
    challenge: str = Field(index=True)
    user_id: int | None = Field(default=None, foreign_key="users.id", index=True)
    purpose: str = Field(index=True)  # "registration" | "login"
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))
