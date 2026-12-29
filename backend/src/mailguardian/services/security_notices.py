"""Security-event notices (#265): the context every security action
records, and the always-on account-change notification.

The catalogue row (#261): a password, TOTP, passkey or recovery-code
change notifies the affected user immediately, always on. The
producers are the account-security endpoints themselves — one call to
:func:`notify_account_change` next to the existing audit entry, and
the outbox (#264) handles delivery. Nothing here talks to a transport,
so a broken mail setup can never fail a password change.

Request context (IP, user-agent) is recorded in the audit log and
rendered in the notification; the user-agent becomes a friendly,
locally derived browser label — a small parser, no cloud lookups, and
the honest fallback is the raw string.
"""

import re
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Request
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings, get_settings
from mailguardian.models import NotificationAttempt, User
from mailguardian.services import outbox
from mailguardian.services.notification_templates import (
    AccountChangeContext,
    SignInAlertContext,
)
from mailguardian.utils import utcnow


def client_ip(request: Request) -> str | None:
    """The connecting client's address."""
    return request.client.host if request.client else None


def user_agent(request: Request) -> str | None:
    """The raw user-agent header, as recorded in the audit log."""
    return request.headers.get("user-agent")


# Browser families in match order: Edge, Opera and Samsung all carry
# "Chrome/" in their user-agents; Chrome carries "Safari/"; so the
# distinguishing token has to be tested first.
_BROWSERS: tuple[tuple[str, str], ...] = (
    (r"Edg(?:e|A|iOS)?/", "Edge"),
    (r"OPR/|Opera", "Opera"),
    (r"SamsungBrowser/", "Samsung Internet"),
    (r"Firefox/", "Firefox"),
    (r"Chrome/", "Chrome"),
    (r"Version/.*Safari/", "Safari"),
)

# Operating systems, likewise ordered: CrOS user-agents also carry
# "X11"; iPhone and iPad are iOS, not macOS.
_OPERATING_SYSTEMS: tuple[tuple[str, str], ...] = (
    (r"Windows", "Windows"),
    (r"iPhone", "iPhone"),
    (r"iPad", "iPad"),
    (r"Android", "Android"),
    (r"Macintosh|Mac OS X", "macOS"),
    (r"CrOS", "ChromeOS"),
    (r"Linux|X11", "Linux"),
)


def friendly_browser(raw: str | None) -> str | None:
    """A friendly, locally derived label for a user-agent string.

    ``"Mozilla/5.0 (X11; Linux x86_64) Firefox/128.0"`` becomes
    ``"Firefox on Linux"``. Unrecognized strings return verbatim — an
    API client's ``python-httpx/1.2`` in an account-change notice is
    exactly what the reader should see — and no header at all is
    ``None``.
    """
    if not raw:
        return None
    browser = next(
        (label for pattern, label in _BROWSERS if re.search(pattern, raw)), None
    )
    operating_system = next(
        (label for pattern, label in _OPERATING_SYSTEMS if re.search(pattern, raw)),
        None,
    )
    if browser and operating_system:
        return f"{browser} on {operating_system}"
    return browser or operating_system or raw


@dataclass(frozen=True)
class SecurityContext:
    """What a security action knows about the request behind it."""

    ip: str | None
    user_agent: str | None

    @property
    def browser(self) -> str | None:
        return friendly_browser(self.user_agent)


def security_context(request: Request) -> SecurityContext:
    """Capture the audit/notification context from one request."""
    return SecurityContext(ip=client_ip(request), user_agent=user_agent(request))


async def notify_account_change(
    session: AsyncSession,
    *,
    user: User,
    context: SecurityContext,
    summary: str,
) -> list[NotificationAttempt]:
    """Queue the always-on account-change notice for one user (#265).

    Always-on means no policy check applies (#261); the outbox still
    sends nothing until a transport and a recipient exist. Each change
    is its own event — no dedupe key, so distinct changes never
    collapse into one mail.
    """
    settings = get_settings()
    return await outbox.enqueue(
        session,
        settings,
        notification_class="security.account_change",
        context=AccountChangeContext(
            summary=summary,
            when=utcnow(),
            ip=context.ip,
            browser=context.browser,
        ),
        recipients=[user.email],
    )


async def admin_recipients(session: AsyncSession, settings: Settings) -> list[str]:
    """Where system-level notifications go (#261's resolution rule).

    The configured role mailbox wins; the default is every global
    admin user's own address.
    """
    if settings.notify_admin_recipients:
        return list(settings.notify_admin_recipients)
    admins = (
        await session.exec(select(User).where(User.is_admin == True))  # noqa: E712
    ).all()
    return [admin.email for admin in admins if admin.email]


# The sign-in alert's cap (#261): at most one notice per recipient per
# hour, so a determined attacker or a flapping connection cannot flood
# a mailbox.
SIGNIN_ALERT_CAP = timedelta(hours=1)


async def _recently_alerted(
    session: AsyncSession, *, recipient: str | None = None, dedupe_key: str | None = None
) -> bool:
    """Whether a sign-in alert already went out within the cap.

    Matched by recipient (a user's mailbox) or by dedupe key (an event
    thread, like one attacker's lockout); superseded attempts never
    counted — they were replaced, not delivered.
    """
    query = (
        select(NotificationAttempt)
        .where(NotificationAttempt.notification_class == "security.signin_alert")
        .where(
            NotificationAttempt.status != "superseded"
        )  # type: ignore[attr-defined]
        .where(NotificationAttempt.created_at >= utcnow() - SIGNIN_ALERT_CAP)
    )
    if recipient is not None:
        query = query.where(NotificationAttempt.recipient == recipient)
    if dedupe_key is not None:
        query = query.where(NotificationAttempt.dedupe_key == dedupe_key)
    recent = (await session.exec(query)).first()
    return recent is not None


async def notify_signin_alert(
    session: AsyncSession,
    *,
    user: User,
    summary: str,
    context: SecurityContext,
    country: str | None = None,
    dedupe_key: str | None = None,
) -> list[NotificationAttempt]:
    """Queue the always-on lockout / suspicious sign-in notice (#266).

    Recipients are the affected user, plus the admin channel when the
    account is an administrator's (#261). One per recipient per hour,
    and one dedupe key per event thread so pending duplicates collapse
    (#264) — flapping cannot flood.
    """
    settings = get_settings()
    if await _recently_alerted(session, recipient=user.email):
        return []
    recipients = [user.email]
    if user.is_admin:
        recipients = [user.email] + [
            email
            for email in await admin_recipients(session, settings)
            if email != user.email
        ]
    return await outbox.enqueue(
        session,
        settings,
        notification_class="security.signin_alert",
        context=SignInAlertContext(
            summary=summary,
            when=utcnow(),
            account_email=user.email,
            ip=context.ip,
            browser=context.browser,
            country=country,
        ),
        recipients=recipients,
        dedupe_key=dedupe_key,
    )


async def notify_lockout(
    session: AsyncSession, *, ip: str | None, failures: int
) -> list[NotificationAttempt]:
    """Queue the always-on lockout notice (#266).

    A lockout is IP-wide and happens before any account is resolved,
    so it reaches the admin channel — the people who can investigate
    an attack in progress. The dedupe key collapses the stream a
    hammering attacker would otherwise produce, and the hourly cap
    bounds it regardless.
    """
    settings = get_settings()
    recipients = await admin_recipients(session, settings)
    if not recipients:
        return []
    # One notice per attacking address per hour, however often the
    # lockout re-trips while it hammers away.
    if await _recently_alerted(session, dedupe_key=f"signin:lockout:{ip}"):
        return []
    return await outbox.enqueue(
        session,
        settings,
        notification_class="security.signin_alert",
        context=SignInAlertContext(
            summary=(
                f"Sign-in attempts from {ip or 'an unknown address'} were "
                f"blocked after {failures} failed attempts"
            ),
            when=utcnow(),
            ip=ip,
        ),
        recipients=recipients,
        dedupe_key=f"signin:lockout:{ip}",
    )
