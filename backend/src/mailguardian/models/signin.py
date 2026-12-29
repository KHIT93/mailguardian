"""Sign-in baselines (#266): what normal looks like for one user.

One row per (user, address) the user has signed in from, with the
country and browser seen there. Detection compares each successful
sign-in against this baseline — a first-seen address, a new device on
a known address, an hour never seen before — and learns as it goes, so
the second sign-in from a new address is quiet. Fully local: the
country comes from the existing GeoIP service when enabled, and
nothing here ever blocks a sign-in.
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, UniqueConstraint
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class SignInBaseline(SQLModel, table=True):
    """One known sign-in origin for one user."""

    __tablename__ = "signin_baselines"
    __table_args__ = (UniqueConstraint("user_id", "ip", name="uq_signin_user_ip"),)

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    ip: str = Field(index=True)
    # ISO country code when the local GeoIP service resolved it.
    country: str | None = None
    # The friendly browser label from the user-agent (#265).
    browser: str | None = None
    sign_in_count: int = 1
    first_seen_at: datetime = Field(default_factory=utcnow, sa_type=DateTime(timezone=True))
    last_seen_at: datetime = Field(default_factory=utcnow, sa_type=DateTime(timezone=True))
