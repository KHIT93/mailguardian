"""Postfix log line parsing (GLOSSARY: Transport Log ingestion).

Parses syslog-style lines into transport events, keyed by the Postfix
queue id so entries can be correlated with registered messages.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}

SYSLOG_RE = re.compile(
    r"^(?P<month>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+"
    r"(?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})\s+"
    r"(?P<host>\S+)\s+(?P<process>\S+?)\[(?P<pid>\d+)\]:\s+(?P<entry>.+)$"
)

QUEUE_ID_RE = re.compile(r"^(?P<qid>[0-9A-F]{10,16}):\s+(?P<entry>.+)$")

STATUS_RE = re.compile(r"\bstatus=(?P<status>sent|deferred|bounced|expired)\b")


@dataclass
class TransportEvent:
    """One parsed log line ready for the Transport Log table."""

    occurred_at: datetime
    event: str
    detail: str
    queue_id: str | None = None


def _syslog_timestamp(month: str, day: str, hour: str, minute: str, second: str) -> datetime:
    """Timestamp with inferred year; syslog has no year. Treated as UTC."""
    now = datetime.now(UTC)
    year = now.year if MONTHS[month] <= now.month else now.year - 1
    return datetime(year, MONTHS[month], int(day), int(hour), int(minute), int(second), tzinfo=UTC)


def _classify_smtpd(entry: str) -> tuple[str, str] | None:
    """smtpd lines describe the connection, not a queue run."""
    if entry.startswith("connect from"):
        return "connect", entry[len("connect from") :].strip()
    if entry.startswith("disconnect from"):
        return "disconnect", entry[len("disconnect from") :].strip()
    if entry.startswith("lost connection"):
        return "disconnect", entry.strip()
    return None


def _classify_queue_entry(entry: str) -> tuple[str, str]:
    """Queue-id lines describe one step of the relay attempt."""
    status = STATUS_RE.search(entry)
    if status:
        return status.group("status"), entry
    if "queue active" in entry:
        return "queue_active", entry
    if "removed" in entry:
        return "removed", entry
    if "message-id=" in entry:
        return "message_id", entry
    if entry.startswith("warning") or entry.startswith("fatal") or entry.startswith("panic"):
        return "warning", entry
    return "info", entry


def parse_postfix_line(line: str) -> TransportEvent | None:
    """Parse one Postfix log line; None when not a Postfix mail line."""
    match = SYSLOG_RE.match(line.strip())
    if match is None:
        return None
    if not match.group("process").startswith("postfix/"):
        return None
    occurred_at = _syslog_timestamp(
        match.group("month"),
        match.group("day"),
        match.group("hour"),
        match.group("minute"),
        match.group("second"),
    )
    entry = match.group("entry")

    if match.group("process") == "postfix/smtpd":
        smtpd = _classify_smtpd(entry)
        if smtpd is not None:
            return TransportEvent(
                occurred_at=occurred_at, event=smtpd[0], detail=smtpd[1]
            )
        return None

    queue_match = QUEUE_ID_RE.match(entry)
    if queue_match is None:
        return None
    event, detail = _classify_queue_entry(queue_match.group("entry"))
    return TransportEvent(
        occurred_at=occurred_at,
        event=event,
        detail=detail,
        queue_id=queue_match.group("qid"),
    )
