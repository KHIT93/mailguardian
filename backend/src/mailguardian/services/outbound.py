"""Outbound notification delivery (#262).

One transport layer for every mail MailGuardian sends itself. The
notification catalogue (#261) decides *what* is sent; this module owns
*how*:

- ``local``  — hand the message to the Postfix stack the appliance
  already runs (the default; no extra dependency).
- ``smtp``   — plain :mod:`smtplib` against any relay or provider
  endpoint; always available from the standard library.
- ``sendgrid`` — the SendGrid API through the optional ``sendgrid``
  extra; offered only when the SDK is importable at runtime.
- ``webhook`` — a signed JSON POST, independent of the local mail stack;
  the channel to reach when Postfix itself is the problem.

Callers hand over an :class:`OutboundMessage` and never talk to a
provider directly. Every failure raises :class:`OutboundError` with an
operator-actionable message; a slow or broken provider must never delay
the milter, an API request or ingestion.
"""

import asyncio
import hashlib
import hmac
import importlib.util
import json
import logging
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import Protocol

import httpx

from mailguardian.config import Settings

logger = logging.getLogger(__name__)


class OutboundError(RuntimeError):
    """A notification could not be delivered; the message is the reason."""


@dataclass
class OutboundMessage:
    """One notification, ready for any transport.

    ``sender``/``reply_to`` fall back to the configured notification
    identity; transports that need a bare address (sendmail's ``-f``,
    SendGrid's API) parse the display name off themselves.
    """

    subject: str
    text: str
    recipients: list[str] = field(default_factory=list)
    html: str | None = None
    sender: str | None = None
    reply_to: str | None = None


@dataclass
class TransportInfo:
    """One transport's availability, as the API and CLI report it."""

    name: str
    available: bool
    reason: str | None = None


class Transport(Protocol):
    """The contract every outbound transport implements."""

    name: str

    def availability(self, settings: Settings) -> tuple[bool, str | None]:
        """Whether this transport can be selected right now, and why not."""
        ...  # pragma: no cover - protocol shape

    async def send(self, settings: Settings, message: OutboundMessage) -> None:
        """Deliver one message or raise :class:`OutboundError`."""
        ...  # pragma: no cover - protocol shape


def _sender_address(value: str) -> str:
    """The bare address behind a From value that may carry a display name."""
    parsed = parseaddr(value)
    return parsed[1] or value


def build_mime(settings: Settings, message: OutboundMessage) -> EmailMessage:
    """Render one notification as a MIME message every transport can send.

    Headers follow the anti-auto-reply rules from #261: notices are
    marked ``auto-generated`` so vacation mails and acknowledgements
    stay quiet.
    """
    sender = message.sender or settings.notify_from
    if not sender:
        raise OutboundError(
            "No sender address configured: set MG_NOTIFY_FROM "
            "(e.g. MG_NOTIFY_FROM=MailGuardian <mailguardian@example.org>)"
        )
    if not message.recipients:
        raise OutboundError("No recipients for this notification")

    mail = EmailMessage()
    mail["From"] = sender
    mail["To"] = ", ".join(message.recipients)
    reply_to = message.reply_to or settings.notify_reply_to
    if reply_to:
        mail["Reply-To"] = reply_to
    mail["Subject"] = message.subject
    mail["Date"] = formatdate(localtime=False, usegmt=True)
    mail["Message-ID"] = make_msgid(domain=_sender_address(sender).rpartition("@")[2])
    mail["Auto-Submitted"] = "auto-generated"
    mail["X-Auto-Response-Suppress"] = "all"
    mail.set_content(message.text)
    if message.html:
        mail.add_alternative(message.html, subtype="html")
    return mail


class LocalTransport:
    """Hand the message to the local Postfix stack via ``sendmail``."""

    name = "local"

    def availability(self, settings: Settings) -> tuple[bool, str | None]:
        # The local handoff is the default and needs no configuration
        # beyond the sendmail path the appliance already manages.
        return True, None

    async def send(self, settings: Settings, message: OutboundMessage) -> None:
        mail = build_mime(settings, message)
        raw = mail.as_bytes()
        sender = _sender_address(message.sender or settings.notify_from)
        args = [settings.sendmail_path, "-i", "-f", sender, "--", *message.recipients]
        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise OutboundError(
                f"Could not run {settings.sendmail_path}: {exc}"
            ) from exc
        _, stderr = await process.communicate(raw)
        if process.returncode != 0:
            detail = stderr.decode(errors="replace").strip()
            raise OutboundError(
                f"sendmail exited with {process.returncode}: {detail}"
            )


class SmtpTransport:
    """Plain :mod:`smtplib` against any relay or provider endpoint."""

    name = "smtp"

    def availability(self, settings: Settings) -> tuple[bool, str | None]:
        if not settings.notify_smtp_host:
            return False, "MG_NOTIFY_SMTP_HOST is not set"
        return True, None

    async def send(self, settings: Settings, message: OutboundMessage) -> None:
        mail = build_mime(settings, message)
        sender = _sender_address(message.sender or settings.notify_from)

        def _deliver() -> None:
            if settings.notify_smtp_security == "ssl":
                client = smtplib.SMTP_SSL(
                    settings.notify_smtp_host or "",
                    settings.notify_smtp_port,
                    timeout=settings.notify_timeout_seconds,
                )
            else:
                client = smtplib.SMTP(
                    settings.notify_smtp_host or "",
                    settings.notify_smtp_port,
                    timeout=settings.notify_timeout_seconds,
                )
            with client:
                if settings.notify_smtp_security == "starttls":
                    client.starttls()
                if settings.notify_smtp_username and settings.notify_smtp_password:
                    client.login(
                        settings.notify_smtp_username, settings.notify_smtp_password
                    )
                client.send_message(
                    mail,
                    from_addr=sender,
                    to_addrs=message.recipients,
                )

        try:
            await asyncio.to_thread(_deliver)
        except (smtplib.SMTPException, OSError) as exc:
            raise OutboundError(f"SMTP delivery failed: {exc}") from exc


class SendGridTransport:
    """The SendGrid API through the optional ``sendgrid`` extra.

    The transport is only offered when the SDK is importable at runtime;
    a configured API key alone is not enough, and a missing package is
    reported as an installation hint rather than an import crash.
    """

    name = "sendgrid"

    def availability(self, settings: Settings) -> tuple[bool, str | None]:
        if not settings.notify_sendgrid_api_key:
            return False, "MG_NOTIFY_SENDGRID_API_KEY is not set"
        if importlib.util.find_spec("sendgrid") is None:
            return False, (
                "The sendgrid package is not installed: "
                "uv sync --extra sendgrid (or pip install sendgrid)"
            )
        return True, None

    async def send(self, settings: Settings, message: OutboundMessage) -> None:
        # Rendered first so identity and recipient validation runs before
        # the SDK is touched.
        build_mime(settings, message)
        sender = _sender_address(message.sender or settings.notify_from)

        def _deliver() -> None:
            # Imported here on purpose: the SDK is optional, and a missing
            # package must never break importing this module.
            from sendgrid import SendGridAPIClient
            from sendgrid.helpers.mail import Mail, ReplyTo

            api_mail = Mail(
                from_email=sender,
                to_emails=message.recipients,
                subject=message.subject,
                plain_text_content=message.text,
                html_content=message.html,
            )
            reply_to = message.reply_to or settings.notify_reply_to
            if reply_to:
                api_mail.reply_to = ReplyTo(reply_to)
            client = SendGridAPIClient(settings.notify_sendgrid_api_key)
            response = client.send(api_mail)
            if response.status_code >= 400:
                body = (
                    response.body.decode(errors="replace")
                    if isinstance(response.body, bytes)
                    else str(response.body)
                )
                raise OutboundError(
                    f"SendGrid rejected the message "
                    f"(HTTP {response.status_code}): {body}"
                )

        try:
            await asyncio.to_thread(_deliver)
        except OutboundError:
            raise
        except Exception as exc:  # noqa: BLE001 — the SDK raises its own types
            raise OutboundError(f"SendGrid delivery failed: {exc}") from exc


class WebhookTransport:
    """A signed JSON POST — mail delivery without a mail stack."""

    name = "webhook"

    def availability(self, settings: Settings) -> tuple[bool, str | None]:
        if not settings.notify_webhook_url:
            return False, "MG_NOTIFY_WEBHOOK_URL is not set"
        return True, None

    async def send(self, settings: Settings, message: OutboundMessage) -> None:
        sender = message.sender or settings.notify_from
        if not sender:
            raise OutboundError("No sender address configured: set MG_NOTIFY_FROM")
        if not message.recipients:
            raise OutboundError("No recipients for this notification")
        payload = {
            "from": sender,
            "to": message.recipients,
            "subject": message.subject,
            "text": message.text,
            "html": message.html,
        }
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        headers = {"Content-Type": "application/json"}
        if settings.notify_webhook_secret:
            digest = hmac.new(
                settings.notify_webhook_secret.encode(), body, hashlib.sha256
            ).hexdigest()
            headers["X-MailGuardian-Signature"] = f"sha256={digest}"
        try:
            async with httpx.AsyncClient(
                timeout=settings.notify_timeout_seconds
            ) as client:
                response = await client.post(
                    settings.notify_webhook_url or "", content=body, headers=headers
                )
        except httpx.HTTPError as exc:
            raise OutboundError(f"Webhook delivery failed: {exc}") from exc
        if response.status_code >= 400:
            raise OutboundError(
                f"Webhook endpoint answered HTTP {response.status_code}: "
                f"{response.text[:200]}"
            )


TRANSPORTS: dict[str, Transport] = {
    transport.name: transport
    for transport in (LocalTransport(), SmtpTransport(), SendGridTransport(), WebhookTransport())
}


def available_transports(settings: Settings) -> list[TransportInfo]:
    """Every transport with its availability, for the API and CLI surfaces."""
    infos: list[TransportInfo] = []
    for name in ("local", "smtp", "sendgrid", "webhook"):
        transport = TRANSPORTS[name]
        available, reason = transport.availability(settings)
        infos.append(TransportInfo(name=name, available=available, reason=reason))
    return infos


async def send_notification(
    settings: Settings, message: OutboundMessage
) -> str:
    """Deliver one notification through the configured transport.

    Returns the transport's name; raises :class:`OutboundError` with an
    actionable reason when the transport is unavailable or the delivery
    fails.
    """
    name = settings.notify_transport
    transport = TRANSPORTS.get(name)
    if transport is None:  # pragma: no cover - pydantic rejects unknown names
        raise OutboundError(f"Unknown transport: {name}")
    available, reason = transport.availability(settings)
    if not available:
        raise OutboundError(f"The {name} transport is unavailable: {reason}")
    await transport.send(settings, message)
    logger.info("Notification delivered via %s to %s", name, message.recipients)
    return name


def build_test_message(
    recipient: str,
    *,
    subject: str | None = None,
    text: str | None = None,
) -> OutboundMessage:
    """The message `mgctl notify test` and the console's button send."""
    return OutboundMessage(
        subject=subject or "MailGuardian test notification",
        text=text
        or (
            "This is a test notification from MailGuardian.\n\n"
            "If you can read this, the delivery transport works.\n"
        ),
        recipients=[recipient],
        html=(
            "<p>This is a test notification from MailGuardian.</p>"
            "<p>If you can read this, the delivery transport works.</p>"
        ),
    )
