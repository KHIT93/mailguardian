"""Suspicious sign-in detection (#266).

"Is this sign-in unusual?" — kept strictly separate from the
brute-force lockout (``audit.assert_sign_in_allowed`` denies; this
module only observes). Each successful sign-in is compared against
the user's baseline of known origins and hours:

- a **new address** the user has never signed in from;
- a **new device** — a browser not seen before on a known address;
- an **unusual time** — an hour of day (UTC) absent from the user's
  recent sign-in history, once that history is long enough to mean
  anything.

The baseline learns on every sign-in, flagged or not, so the second
sign-in from a new address is quiet; GeoIP enriches the alert with the
country through the existing local service when enabled. Everything is
a local heuristic; the detection never blocks a sign-in by itself, and
a failure inside it must never fail one either — the callers run it
after their own commit, and it rolls its partial writes back and logs.
"""

import logging
from datetime import UTC, timedelta

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.audit import log_action
from mailguardian.models import AuditLog, User
from mailguardian.models.signin import SignInBaseline
from mailguardian.services import security_notices
from mailguardian.services.geoip import GeoIPService
from mailguardian.services.security_notices import SecurityContext
from mailguardian.utils import utcnow

logger = logging.getLogger(__name__)

# How much sign-in history backs the unusual-hour signal: below this
# many recent sign-ins the hour says nothing (new users sign in at all
# hours), and the history only spans this long.
HOUR_HISTORY_SIGN_INS = 10
HOUR_HISTORY_WINDOW = timedelta(days=30)


async def _recent_sign_in_history(
    session: AsyncSession, user: User
) -> tuple[set[int], int]:
    """The UTC hours of day this user recently signed in at, and how
    many sign-ins that history covers."""
    since = utcnow() - HOUR_HISTORY_WINDOW
    entries = (
        await session.exec(
            select(AuditLog.created_at)
            .where(AuditLog.actor_id == user.id)
            .where(AuditLog.action.in_(("auth.login", "auth.passkey_login")))  # type: ignore[attr-defined]
            .where(AuditLog.created_at >= since)
        )
    ).all()
    hours = {as_utc_hour(entry) for entry in entries}
    return hours, len(entries)


def as_utc_hour(value: object) -> int:
    """The UTC hour of an audit timestamp (test seam: naive → UTC)."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).hour  # type: ignore[attr-defined]


async def evaluate(
    session: AsyncSession,
    *,
    user: User,
    context: SecurityContext,
    geoip: GeoIPService | None = None,
) -> list[str]:
    """Compare one sign-in against the baseline; return the reasons it
    is unusual (empty when it is not). Learns the origin either way.
    """
    now = utcnow()
    country = geoip.country(context.ip) if geoip is not None else None
    browser = context.browser

    baseline = (
        await session.exec(
            select(SignInBaseline)
            .where(SignInBaseline.user_id == user.id)
            .where(SignInBaseline.ip == (context.ip or ""))
        )
    ).first()

    reasons: list[str] = []
    if baseline is None:
        reasons.append("new_address")
    else:
        if browser is not None and baseline.browser != browser:
            reasons.append("new_device")
        hours, history = await _recent_sign_in_history(session, user)
        # The hour check only speaks once there is history to compare
        # against; ten recent sign-ins is "this user has a rhythm".
        if history >= HOUR_HISTORY_SIGN_INS and as_utc_hour(now) not in hours:
            reasons.append("unusual_hour")

    # Learn: the flagged origin becomes a known one, so the very next
    # sign-in from it is quiet — flapping cannot stream alerts.
    if baseline is None:
        session.add(
            SignInBaseline(
                user_id=user.id,
                ip=context.ip or "",
                country=country,
                browser=browser,
                first_seen_at=now,
                last_seen_at=now,
            )
        )
    else:
        baseline.sign_in_count += 1
        baseline.last_seen_at = now
        baseline.country = country
        baseline.browser = browser
        session.add(baseline)
    await session.flush()
    return reasons


_SUMMARIES = {
    "new_address": "A sign-in from a new address",
    "new_device": "A sign-in from a new device",
    "unusual_hour": "A sign-in at an unusual time",
}


async def record_sign_in(
    session: AsyncSession,
    *,
    user: User,
    context: SecurityContext,
    geoip: GeoIPService | None = None,
) -> list[str]:
    """Observe one successful sign-in; audit and notify when unusual.

    Called after the caller's own commit — a failure in here must
    never fail the sign-in, so partial writes are rolled back and the
    sign-in stands.
    """
    try:
        reasons = await evaluate(session, user=user, context=context, geoip=geoip)
    except Exception:  # noqa: BLE001 — observation must never block sign-in
        await session.rollback()
        logger.warning("Sign-in detection failed; the sign-in stands", exc_info=True)
        return []
    if not reasons:
        await session.commit()
        return []
    country = geoip.country(context.ip) if geoip is not None else None
    await log_action(
        session,
        action="auth.signin_unusual",
        actor_id=user.id,
        target_type="user",
        target_id=user.uuid,
        ip=context.ip,
        detail={
            "reasons": reasons,
            "user_agent": context.user_agent,
            "browser": context.browser,
            "country": country,
        },
    )
    await security_notices.notify_signin_alert(
        session,
        user=user,
        summary=_SUMMARIES[reasons[0]],
        context=context,
        country=country,
        dedupe_key=f"signin:{user.uuid}",
    )
    await session.commit()
    return reasons
