"""Notification API schemas (#262).

The transport layer's public surface: which outbound transports are
configured and available, and the result of a test send.
"""

import re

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
