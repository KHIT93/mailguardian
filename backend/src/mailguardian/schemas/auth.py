"""Auth API schemas."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field

from mailguardian.schemas.user import UserRead


class FirstRunStatus(BaseModel):
    """Whether the console still needs its first administrator."""

    needs_bootstrap: bool


class BootstrapRequest(BaseModel):
    """First-run setup: create the initial administrator."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str | None = None
    # Required only when MG_BOOTSTRAP_TOKEN is configured (#241).
    bootstrap_token: str | None = None


class LoginRequest(BaseModel):
    """Password sign-in, optionally completed with a second factor."""

    email: EmailStr
    password: str
    totp_code: str | None = None
    recovery_code: str | None = None


class TokenResponse(BaseModel):
    """A freshly issued session token."""

    token: str
    expires_at: datetime
    user: UserRead


class UserDomainRead(BaseModel):
    """A domain a user belongs to."""

    uuid: uuid.UUID
    domain_name: str
    is_admin: bool


class MeResponse(BaseModel):
    """The signed-in user with their domain memberships."""

    user: UserRead
    domains: list[UserDomainRead]


class UpdateProfileRequest(BaseModel):
    """Self-service profile and password updates."""

    name: str | None = None
    current_password: str | None = None
    new_password: str | None = Field(default=None, min_length=8, max_length=128)
    # Digest preferences (#269): None keeps the current setting.
    digest_frequency: Literal["daily", "weekly", "off"] | None = None
    digest_metadata_level: Literal["full", "sender", "counts"] | None = None


class TotpRegisterResponse(BaseModel):
    """A pending TOTP enrollment: secret plus provisioning URI."""

    secret: str
    otpauth_uri: str


class TotpVerifyRequest(BaseModel):
    """A TOTP code confirming an enrollment or a disable request."""

    code: str


class RecoveryCodesResponse(BaseModel):
    """One-time recovery codes — shown exactly once."""

    codes: list[str]


class RegenerateRecoveryRequest(BaseModel):
    """Password confirmation for regenerating recovery codes."""

    password: str


class PasskeyLoginBeginRequest(BaseModel):
    """Start a passkey sign-in for an account."""

    email: EmailStr


class PasskeyFinishRequest(BaseModel):
    """A WebAuthn ceremony result from the browser."""

    credential: dict[str, Any]
    label: str | None = None


class PasskeyRead(BaseModel):
    """A registered passkey."""

    uuid: uuid.UUID
    label: str | None
    created_at: datetime
    last_used_at: datetime | None
