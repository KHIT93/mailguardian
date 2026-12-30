"""Notification API schemas (#262, #261, #264).

The transport layer's public surface: which outbound transports are
configured and available, the result of a test send, the notification
catalogue with each class's opt-in policy, and the delivery log.
"""

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

# Deliberately permissive: the transport layer's job is delivery, not
# address policy. One @ and one . after it catches typos without
# rejecting unusual-but-valid addresses.
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class TransportRead(BaseModel):
    """One outbound transport and whether it can be selected right now."""

    name: str
    available: bool
    reason: str | None = None


class NotificationClassRead(BaseModel):
    """One catalogue entry: what it is, who gets it, and its policy.

    ``enabled`` is the current opt-in state (always true for always-on
    and manual classes); ``setting`` names the ``MG_*`` variable behind
    a toggleable one. ``status`` is honest about producers that have
    not landed yet — a planned class sends nothing regardless of its
    toggle.
    """

    key: str
    title: str
    description: str
    recipient: str
    policy: Literal["always-on", "toggleable", "manual"]
    enabled: bool
    default_enabled: bool
    setting: str | None = None
    status: Literal["active", "planned"]


class NotificationTestRequest(BaseModel):
    """Send one test notification through the configured transport."""

    recipient: str
    subject: str | None = None
    text: str | None = None

    @field_validator("recipient")
    @classmethod
    def recipient_looks_like_mail(cls, value: str) -> str:
        if not EMAIL_PATTERN.match(value):
            raise ValueError("recipient must be an email address")
        return value


class NotificationTestResult(BaseModel):
    """What the test send used, and where it went."""

    transport: str
    recipient: str


class NotificationAttemptRead(BaseModel):
    """One row of the delivery log (#264): what, to whom, and how it went."""

    uuid: UUID
    notification_class: str
    template_version: int
    recipient: str
    subject: str
    status: Literal["pending", "sent", "failed", "superseded"]
    attempts: int
    last_error: str | None = None
    dedupe_key: str | None = None
    created_at: datetime
    sent_at: datetime | None = None
    next_attempt_at: datetime | None = None


class AlertStateRead(BaseModel):
    """One system check's alert state (#267): live, quiet, or snoozed."""

    check: str
    title: str
    impact: str
    state: Literal["ok", "active"]
    first_failed_at: datetime | None = None
    last_checked_at: datetime | None = None
    last_notified_at: datetime | None = None
    acknowledged: bool = False
    snoozed_until: datetime | None = None


class AlertSnoozeRequest(BaseModel):
    """Pause one check's reminders until a deadline."""

    minutes: int = Field(default=240, ge=1, le=24 * 60 * 7)


class DigestTestRequest(BaseModel):
    """Send one user's digest right now (#269).

    Omitted user_uuid tests the caller's own digest; an administrator
    may name any user.
    """

    user_uuid: UUID | None = None


class DigestTestResult(BaseModel):
    """What the test digest rendered, and where it went."""

    recipient: str
    held: int
