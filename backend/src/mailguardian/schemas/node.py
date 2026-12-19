"""Node API schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class NodeCreate(BaseModel):
    """Payload for registering a new node."""

    hostname: str = Field(min_length=1, max_length=255)
    kind: str = "primary"
    version: str | None = None
    address: str | None = None
    enabled: bool = True


class NodeRead(BaseModel):
    """Node representation returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    uuid: UUID
    hostname: str
    kind: str
    version: str | None
    address: str | None
    enabled: bool
    created_at: datetime
    updated_at: datetime
