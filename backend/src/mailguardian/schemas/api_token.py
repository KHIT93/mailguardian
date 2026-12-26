"""API token schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ApiTokenCreate(BaseModel):
    """Creating a named long-lived token for the signed-in user."""

    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Token name must not be empty")
        return cleaned


class ApiTokenRead(BaseModel):
    """One API token as listed after creation."""

    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    name: str
    created_at: datetime
    last_used_at: datetime | None


class ApiTokenCreated(ApiTokenRead):
    """A newly created token; the plaintext value is shown only once."""

    token: str
