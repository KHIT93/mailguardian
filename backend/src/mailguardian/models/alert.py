"""System alert state (#267): memory for the dashboard's probes.

Probes are request-time; alerts need to know what was true last cycle.
One row per check — services, queue depth and age, disk, database —
carrying the confirmed state, the confirmation streaks that damp
flapping, the acknowledgement/snooze the operator set, and when the
current episode last led to a notification.
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime
from sqlmodel import Field, SQLModel

STATE_OK = "ok"
STATE_ACTIVE = "active"


class SystemAlertState(SQLModel, table=True):
    """The persistent state of one system check."""

    __tablename__ = "system_alert_states"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    # The check key from the engine's registry (e.g. "service.postfix").
    check: str = Field(index=True, unique=True)
    state: str = Field(default=STATE_OK, index=True)
    # Consecutive failing/passing evaluations — a check only becomes
    # active after failing twice and only recovers after passing
    # twice, so a service that flaps faster than two cycles never
    # alerts (#267: no stream of alerts).
    fail_streak: int = 0
    ok_streak: int = 0
    first_failed_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    last_checked_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    # When this episode last produced a started or reminder
    # notification — the reminder interval counts from here.
    last_notified_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    # Operator controls (#267): acknowledged stops reminders for this
    # episode; snoozed_until pauses them until a deadline.
    acked_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    snoozed_until: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
