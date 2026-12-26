"""Scheduler task API schemas."""

import datetime
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SchedulerTaskCreate(BaseModel):
    """Scheduling a registered handler."""

    name: str
    interval_seconds: int = Field(ge=30, le=86_400 * 7)
    payload: dict[str, Any] = {}


class SchedulerTaskUpdate(BaseModel):
    """Toggling or rescheduling a task."""

    enabled: bool | None = None
    interval_seconds: int | None = Field(default=None, ge=30, le=86_400 * 7)


class SchedulerOffsetUpdate(BaseModel):
    """Rewinding or advancing a log-ingestion task's file offset."""

    offset: int = Field(ge=0)


class SchedulerTaskRead(BaseModel):
    """A scheduled task and its last outcome."""

    model_config = ConfigDict(from_attributes=True)

    uuid: uuid.UUID
    name: str
    interval_seconds: int
    payload: dict[str, Any]
    enabled: bool
    next_run_at: datetime.datetime
    last_run_at: datetime.datetime | None
    last_status: str | None
    last_error: str | None
