"""Notification attempts: the outbox and delivery log (#264).

One row per notification per recipient. Pending rows are the outbox
the scheduler drains through the transport layer (#262); every state
afterwards — sent, failed, superseded — is the delivery log the
console shows. The rendered content is stored at enqueue time, so a
row always shows exactly what was meant to go out, under the template
version that produced it (#263).
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow

# pending   — queued, waiting for the drain job (possibly in backoff).
# sent      — delivered through a transport; sent_at carries when.
# failed    — terminal after notify_retry_attempts; last_error says why.
# superseded — replaced before sending: a newer row for the same
#              dedupe key won (outage recovery, flapping), or the
#              class's toggle was switched off while it sat queued.
STATUS_PENDING = "pending"
STATUS_SENT = "sent"
STATUS_FAILED = "failed"
STATUS_SUPERSEDED = "superseded"


class NotificationAttempt(SQLModel, table=True):
    """One notification attempt: what, to whom, and how it went."""

    __tablename__ = "notification_attempts"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    # The catalogue key (#261) and the template version that rendered.
    notification_class: str = Field(index=True)
    template_version: int = 1
    recipient: str = Field(index=True)
    # The rendered content, captured at enqueue (#263): the log shows
    # exactly what was sent, and a retry sends what was meant.
    subject: str
    text: str
    html: str | None = None
    status: str = Field(default=STATUS_PENDING, index=True)
    attempts: int = 0
    last_error: str | None = None
    # One identity per event thread: an alert's start/reminder/recovery
    # rows share it, so only the newest pending row is ever sent.
    dedupe_key: str | None = Field(default=None, index=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        index=True,
        sa_type=DateTime(timezone=True),
    )
    sent_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    # Retry backoff: not before this time. Null means due immediately.
    next_attempt_at: datetime | None = Field(
        default=None,
        index=True,
        sa_type=DateTime(timezone=True),
    )
