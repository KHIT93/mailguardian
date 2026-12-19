"""User API schemas."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr


class UserRead(BaseModel):
    """User representation returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    uuid: uuid.UUID
    email: EmailStr
    name: str | None
    is_admin: bool
    is_active: bool
    totp_enabled: bool
    created_at: datetime
    updated_at: datetime
