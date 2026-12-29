"""Notification API schemas (#262, #261).

The transport layer's public surface: which outbound transports are
configured and available, the result of a test send, and the
notification catalogue with each class's opt-in policy.
"""

import re
from typing import Literal

from pydantic import BaseModel, field_validator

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
