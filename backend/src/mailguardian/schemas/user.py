"""User API schemas."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserRead(BaseModel):
    """User representation returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    uuid: uuid.UUID
    email: EmailStr
    name: str | None
    is_admin: bool
    is_active: bool
    totp_enabled: bool
    # Digest preferences (#269): None inherits the effective default.
    digest_frequency: Literal["daily", "weekly", "off"] | None
    digest_metadata_level: Literal["full", "sender", "counts"] | None
    created_at: datetime
    updated_at: datetime


class UserCreate(BaseModel):
    """Administrator creating a user."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str | None = None
    is_admin: bool = False


class UserUpdate(BaseModel):
    """Administrator updating a user."""

    name: str | None = None
    is_admin: bool | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)
