"""Small shared helpers."""

from datetime import UTC, datetime


def utcnow() -> datetime:
    """Return the current timezone-aware UTC time."""
    return datetime.now(UTC)


def as_aware(value: datetime) -> datetime:
    """Interpret a timestamp as UTC, whatever the driver returned.

    SQLite hands back naive datetimes (and a session's identity map
    can hold both flavors at once after a refresh); PostgreSQL is
    consistent. Normalizing at the comparison keeps the code
    dialect-neutral (CONVENTIONS: tests must pass on both).
    """
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value
