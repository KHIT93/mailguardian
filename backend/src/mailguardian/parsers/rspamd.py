"""Rspamd log line parsing.

Best-effort parsing of the standard Rspamd task log line, used to
annotate messages when the milter was bypassed.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

SYSLOG_RE = re.compile(
    r"^(?P<month>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+"
    r"(?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})\s+"
    r"(?P<host>\S+)\s+rspamd\[\d+\]:\s+(?P<entry>.+)$"
)

TASK_RE = re.compile(
    r"qid:\s*<(?P<qid>[^>]+)>;.*?"
    r"action:\s*(?P<action>[^;]+);.*?"
    r"score:\s*(?P<score>[-\d.]+)/(?P<required>[-\d.]+)"
)

MONTHS = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}


@dataclass
class RspamdLogEvent:
    """One Rspamd scan observed in the log."""

    occurred_at: datetime
    queue_id: str
    action: str
    score: float
    required_score: float


def _timestamp(month: str, day: str, hour: str, minute: str, second: str) -> datetime:
    now = datetime.now(UTC)
    year = now.year if MONTHS[month] <= now.month else now.year - 1
    return datetime(year, MONTHS[month], int(day), int(hour), int(minute), int(second), tzinfo=UTC)


def parse_rspamd_line(line: str) -> RspamdLogEvent | None:
    """Parse one Rspamd task log line; None for anything else."""
    match = SYSLOG_RE.match(line.strip())
    if match is None:
        return None
    task = TASK_RE.search(match.group("entry"))
    if task is None:
        return None
    occurred_at = _timestamp(
        match.group("month"),
        match.group("day"),
        match.group("hour"),
        match.group("minute"),
        match.group("second"),
    )
    return RspamdLogEvent(
        occurred_at=occurred_at,
        queue_id=task.group("qid"),
        action=task.group("action").strip(),
        score=float(task.group("score")),
        required_score=float(task.group("required")),
    )
