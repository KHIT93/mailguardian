"""Node API schemas."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class NodeCreate(BaseModel):
    """Payload for registering a new node."""

    hostname: str = Field(min_length=1, max_length=255)
    kind: str = "primary"
    version: str | None = None
    address: str | None = None
    enabled: bool = True


class NodeUpdate(BaseModel):
    """Mutable node fields — the hostname is the fleet identity, not a
    setting; the role is a property of the machine, not of the row."""

    address: str | None = None
    enabled: bool | None = None


class NodeRead(BaseModel):
    """Node representation returned by the API.

    ``last_report`` is the node's own heartbeat snapshot (#240):
    services, queue, disk and load as of ``last_seen_at``. A node that
    never reported carries an empty report.
    """

    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    hostname: str
    kind: str
    version: str | None
    address: str | None
    enabled: bool
    offline: bool
    last_seen_at: datetime | None
    last_report: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class NodeCommandRead(BaseModel):
    """One dispatched command and how it ended."""

    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    command: str
    payload: dict[str, Any] = Field(default_factory=dict)
    status: str
    result: str | None
    error: str | None
    created_at: datetime
    claimed_at: datetime | None
    finished_at: datetime | None


class NodeQueuePage(BaseModel):
    """A node's Postfix queue, from its heartbeat snapshot.

    ``available`` is false while the node has not reported a queue
    yet; the entries are at most the report cap, with ``depth`` always
    the true count.
    """

    available: bool
    as_of: datetime | None = None
    depth: int = 0
    entries: list[dict[str, Any]] = Field(default_factory=list)
