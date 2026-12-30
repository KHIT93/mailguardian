"""The system alert state engine (#267).

The dashboard probes are request-time; this engine gives them memory.
A scheduler job (``system.checks``) probes the mail core on every run
— services, queue depth and age, disk, database — and each check's
result is folded into persistent state:

- **Confirmation damping.** A check must fail two consecutive runs
  before its problem is real, and pass two before it has recovered, so
  a service flapping faster than two cycles never alerts.
- **One thread.** Every system alert — started, reminder, recovered —
  shares one outbox dedupe key, so an outage of the *transport* recovers
  with the newest state, never the backlog (#264), and one root cause
  that trips several checks produces one mail with the rest as
  "Also affected".
- **Impact wording.** Every check carries its plain-language impact —
  mail stopped, deferred, or passing unscanned — so an admin knows
  what to do without reading a graph.
- **Acknowledgement and snooze.** An acknowledged episode stays quiet
  until it recovers; a snooze pauses reminders until its deadline.
- **The database problem.** The critical check (database) cannot alert
  through a database it cannot reach: with
  ``MG_NOTIFY_CRITICAL_TRANSPORT`` configured it bypasses the outbox
  and sends directly through that second transport (#262) — webhook is
  the intended value, a channel with no mail stack and no database in
  the way.

Node-offline alerts live with the fleet layer that owns node state
(``services/fleet.py``, #240).
"""

import logging
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import NotificationAttempt
from mailguardian.models.alert import STATE_ACTIVE, STATE_OK, SystemAlertState
from mailguardian.services import outbound, outbox, security_notices, system
from mailguardian.services.notification_templates import (
    SystemAlertContext,
    build_outbound_message,
)
from mailguardian.utils import as_aware, utcnow

logger = logging.getLogger(__name__)

# One dedupe key for the whole system-alert thread (#261: one message
# when a problem starts, reminders, one when it clears — the same
# thread).
ALERT_THREAD = "system.alert"

# Consecutive failing/passing evaluations before a state change counts.
CONFIRM_RUNS = 2


@dataclass(frozen=True)
class CheckDef:
    """One check: what it is called, and what it means for mail."""

    key: str
    title: str
    impact: str
    critical: bool = False


# Registry order is severity order: the first newly-active check of a
# burst is the alert's headline, the rest ride as "Also affected".
CHECKS: dict[str, CheckDef] = {
    check.key: check
    for check in (
        CheckDef(
            key="service.postfix",
            title="Postfix is not running",
            impact="Incoming and outgoing mail is stopped.",
        ),
        CheckDef(
            key="service.rspamd",
            title="Rspamd is not running",
            impact=(
                "Mail is not being scanned; delivery depends on the "
                "milter enforcement setting — it is deferred or passes "
                "unscanned."
            ),
        ),
        CheckDef(
            key="service.redis",
            title="Redis is not running",
            impact=(
                "Allow/block list updates and Bayes history are "
                "unavailable; filtering continues from its last known "
                "state."
            ),
        ),
        CheckDef(
            key="service.clamav",
            title="ClamAV is not running",
            impact="Mail passes without virus scanning.",
        ),
        CheckDef(
            key="queue.depth",
            title="The mail queue is very deep",
            impact="Mail is delayed but flowing — expect slow delivery.",
        ),
        CheckDef(
            key="queue.age",
            title="The mail queue has stuck mail",
            impact=(
                "Mail has been waiting in the queue past its deadline; "
                "recipients are not receiving it."
            ),
        ),
        CheckDef(
            key="disk.space",
            title="Disk is nearly full",
            impact=(
                "New mail may stop being accepted and quarantine "
                "storage may fail."
            ),
        ),
        CheckDef(
            key="database",
            title="The console cannot reach its database",
            impact=(
                "The console and monitoring are blind; mail itself "
                "keeps flowing."
            ),
            critical=True,
        ),
    )
}


# --- The probe layer --------------------------------------------------------


async def probe_checks(
    settings: Settings,
    session: AsyncSession,
    *,
    rspamd: Any = None,
    redis: Any = None,
) -> dict[str, bool]:
    """Run every check; the key is the result (True = healthy).

    Probes that cannot run at all — no systemd in a container, no
    clamscan on the host — are simply absent: an install without a
    component never alerts about it.
    """

    async def service_up(systemctl: str, name: str) -> bool | None:
        return await system.systemd_service_active(systemctl, name)

    results: dict[str, bool] = {}

    postfix = await service_up(settings.systemctl_path, "postfix")
    if postfix is not None:
        results["service.postfix"] = postfix

    if rspamd is not None:
        try:
            results["service.rspamd"] = bool(await rspamd.ping())
        except Exception:  # noqa: BLE001 — any failure means down
            results["service.rspamd"] = False

    if redis is not None:
        try:
            await redis.ping()
            results["service.redis"] = True
        except Exception:  # noqa: BLE001
            results["service.redis"] = False

    if await system.run_command([settings.clamscan_path, "--version"]) is not None:
        results["service.clamav"] = True

    # Queue: depth and the oldest entry's age.
    queue = await system.run_command([settings.postqueue_path, "-j"])
    if queue is not None and queue.code == 0:
        entries = [line for line in queue.output.splitlines() if line.strip()]
        oldest = _oldest_queue_arrival(entries)
        results["queue.depth"] = len(entries) < settings.notify_alert_queue_depth
        if oldest is not None:
            results["queue.age"] = (
                datetime.now(UTC) - oldest
            ) < timedelta(minutes=settings.notify_alert_queue_age_minutes)

    # Disk: the filesystem holding the message store.
    store = Path(settings.message_store_dir).resolve()
    usage = shutil.disk_usage(store)
    results["disk.space"] = (
        usage.used * 100 / usage.total < settings.notify_alert_disk_percent
    )

    # Database: a trivial round trip — the job could not run without
    # one, so this catches degradation, while the scheduler's watchdog
    # covers a full outage.
    try:
        await session.exec(text("SELECT 1"))  # type: ignore[arg-type]
        results["database"] = True
    except Exception:  # noqa: BLE001
        results["database"] = False

    return results


def _oldest_queue_arrival(entries: list[str]) -> datetime | None:
    """The oldest ``arrival_time`` in postqueue -j lines, if any parse."""
    import json

    oldest: datetime | None = None
    for line in entries:
        try:
            arrival = json.loads(line).get("arrival_time")
            stamp = datetime.fromtimestamp(float(arrival or 0), tz=UTC)
        except (ValueError, TypeError, json.JSONDecodeError):
            continue
        if oldest is None or stamp < oldest:
            oldest = stamp
    return oldest


# --- The state engine -------------------------------------------------------


async def _state_row(session: AsyncSession, check: str) -> SystemAlertState:
    row = (
        await session.exec(
            select(SystemAlertState).where(SystemAlertState.check == check)
        )
    ).first()
    if row is None:
        row = SystemAlertState(check=check)
        session.add(row)
    return row


async def evaluate(
    session: AsyncSession,
    settings: Settings,
    results: dict[str, bool],
) -> dict[str, int]:
    """Fold one round of probe results into state; notify on changes.

    Returns a summary ``{"active": n, "started": n, "reminded": n,
    "recovered": n}``. At most one mail per category: a burst of new
    failures is one alert with the rest as related, one reminder
    covers everything due, and one recovery mail covers everything
    that cleared.
    """
    now = utcnow()
    rows: dict[str, SystemAlertState] = {}
    for key in CHECKS:
        rows[key] = await _state_row(session, key)

    newly_active: list[str] = []
    recovered: list[str] = []
    for key, healthy in results.items():
        check = CHECKS.get(key)
        row = rows.get(key)
        if check is None or row is None:
            continue
        row.last_checked_at = now
        if healthy:
            row.fail_streak = 0
            if row.state == STATE_ACTIVE:
                row.ok_streak += 1
                if row.ok_streak >= CONFIRM_RUNS:
                    row.state = STATE_OK
                    row.ok_streak = 0
                    row.acked_at = None
                    row.snoozed_until = None
                    recovered.append(key)
            session.add(row)
        else:
            row.ok_streak = 0
            if row.state == STATE_OK:
                row.fail_streak += 1
                if row.fail_streak >= CONFIRM_RUNS:
                    row.state = STATE_ACTIVE
                    row.fail_streak = 0
                    row.first_failed_at = now
                    row.acked_at = None
                    row.snoozed_until = None
                    newly_active.append(key)
            session.add(row)
    await session.flush()

    summary = {
        "active": sum(1 for r in rows.values() if r.state == STATE_ACTIVE),
        "started": 0,
        "reminded": 0,
        "recovered": 0,
    }

    # Recovery first: news that things are better never waits.
    if recovered:
        await _notify(
            session,
            settings,
            state="recovered",
            keys=recovered,
            now=now,
        )
        summary["recovered"] = len(recovered)
        for key in recovered:
            rows[key].first_failed_at = None

    if newly_active:
        await _notify(
            session,
            settings,
            state="started",
            keys=newly_active,
            now=now,
        )
        summary["started"] = len(newly_active)
        for key in newly_active:
            rows[key].last_notified_at = now

    # Reminders: every still-active, unacknowledged, unsnoozed check
    # whose last notice is past the interval — one mail for all of them.
    # (as_aware: SQLite hands back naive timestamps.)
    reminder_due = [
        key
        for key, row in rows.items()
        if row.state == STATE_ACTIVE
        and results.get(key) is False
        and row.acked_at is None
        and (row.snoozed_until is None or as_aware(row.snoozed_until) <= now)
        and (
            row.last_notified_at is None
            or as_aware(row.last_notified_at)
            <= now - timedelta(hours=settings.notify_alert_reminder_hours)
        )
    ]
    if reminder_due:
        await _notify(session, settings, state="reminder", keys=reminder_due, now=now)
        summary["reminded"] = len(reminder_due)
        for key in reminder_due:
            rows[key].last_notified_at = now

    await session.commit()
    return summary


async def _notify(
    session: AsyncSession,
    settings: Settings,
    *,
    state: str,
    keys: list[str],
    now: datetime,
) -> list[NotificationAttempt]:
    """Send one system-alert mail: the primary check plus the rest."""
    ordered = [key for key in CHECKS if key in keys]
    primary = CHECKS[ordered[0]]
    related = [CHECKS[key].title for key in ordered[1:]]

    context = SystemAlertContext(
        title=primary.title,
        impact=primary.impact,
        state=state,  # type: ignore[arg-type]
        when=now,
        related=related,
        reminder_hours=settings.notify_alert_reminder_hours,
    )
    recipients = await security_notices.admin_recipients(session, settings)
    if not recipients:
        return []

    # Critical checks with a second transport configured bypass the
    # outbox entirely (#267): the database the alert is about cannot be
    # the thing the alert depends on.
    if primary.critical and settings.notify_critical_transport:
        await _send_direct(settings, context, recipients)
        return []

    try:
        return await outbox.enqueue(
            session,
            settings,
            notification_class="system.alert",
            context=context,
            recipients=recipients,
            dedupe_key=ALERT_THREAD,
        )
    except Exception:  # noqa: BLE001 — enqueue failing means the DB is down
        logger.warning("System alert could not reach the outbox", exc_info=True)
        if primary.critical:
            await _send_direct(settings, context, recipients)
        return []


async def _send_direct(
    settings: Settings, context: SystemAlertContext, recipients: list[str]
) -> None:
    """Send one critical alert straight through the second transport."""
    transport = settings.notify_critical_transport
    message = build_outbound_message("system.alert", context, recipients, settings)
    try:
        # A dedicated client for the configured transport, selected by
        # name exactly like the primary one (#262).
        await outbound.TRANSPORTS[transport or ""].send(settings, message)
    except Exception:  # noqa: BLE001 — the outbox is gone; this is last resort
        logger.warning(
            "Critical alert direct send via %s failed", transport, exc_info=True
        )


async def run_checks(
    session: AsyncSession,
    settings: Settings,
    *,
    rspamd: Any = None,
    redis: Any = None,
) -> dict[str, int]:
    """Probe everything, then evaluate — the scheduler job's body."""
    results = await probe_checks(settings, session, rspamd=rspamd, redis=redis)
    return await evaluate(session, settings, results)
