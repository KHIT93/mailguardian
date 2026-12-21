"""Dashboard API schemas (GLOSSARY: Dashboard)."""

from datetime import datetime

from pydantic import BaseModel


class ServiceStatus(BaseModel):
    """One component of the mail core, probed."""

    name: str
    up: bool | None  # None: the probe could not tell
    version: str | None = None
    detail: str | None = None


class SystemStatus(BaseModel):
    """The admin's at-a-glance view of system health."""

    services: list[ServiceStatus]
    load: dict[str, float]


class QueueRecipient(BaseModel):
    """One recipient of a queued message, with its delay reason."""

    address: str
    delay_reason: str | None = None


class QueueEntry(BaseModel):
    """One message in the Postfix queue (postqueue -j, parsed)."""

    queue_id: str
    queue_name: str
    arrival_time: datetime
    message_size: int
    sender: str
    recipients: list[QueueRecipient]


class QueuePage(BaseModel):
    """The Postfix mail queue; ``available`` is false when postqueue
    itself cannot run (e.g. no Postfix on this host)."""

    items: list[QueueEntry]
    available: bool


class QueueActionResult(BaseModel):
    """The outcome of one queue management action."""

    queue_id: str
    action: str
    output: str | None
