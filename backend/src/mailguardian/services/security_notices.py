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

from fastapi import Request
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import get_settings
from mailguardian.models import NotificationAttempt, User
from mailguardian.services import outbox
from mailguardian.services.notification_templates import AccountChangeContext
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
