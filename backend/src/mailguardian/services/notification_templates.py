"""Notification templates and sender identity (#263).

The catalogue (#261, ``notification_defs.py``) decides *what* may be
sent; this module owns the content. Every catalogue class renders its
subject, plain text and HTML from one shared layout, and every render
carries a template version so the outbox (#264) can tie a sent row to
the wording that produced it.

Content rules, enforced here and pinned by tests:

- **One layout, inline styles only.** No remote assets — no images, no
  web fonts, no tracking pixels — so nothing in a notification phones
  home and previewers render it offline.
- **Links point into the authenticated console** at the configured
  base URL and survive the sign-in redirect (#252): the console's auth
  middleware remembers the target page. Links are built only from the
  base URL and static console paths — never from message data, and
  never tokenized.
- **Opening a link never changes anything.** Mail scanners and
  previewers follow links; every action needs a signed-in button press
  in the console.
- **Sender and subject text are hostile**: escaped on the way into
  HTML, whitespace-collapsed on the way into a subject header, and
  never turned into links.
- **Calm wording** in the console's verdict language (#251), answering
  the three questions at the top: what happened, is mail affected,
  what should I do.

Producers (#265–#269) pass a typed context; the renderers here own
layout, boilerplate and links, and the contexts carry the facts plus
the few phrases only the producer can word (what changed, which check
failed, why a sign-in is unusual).
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import escape
from typing import Any, Literal

from mailguardian.config import Settings
from mailguardian.services import outbound
from mailguardian.services.notification_defs import CATALOGUE_BY_KEY
from mailguardian.utils import as_aware

# --- Shared content -------------------------------------------------------

# Every subject carries the product name so recipients can filter, and
# nothing else — alarm words and exclamation marks are phishing shapes.
SUBJECT_PREFIX = "MailGuardian: "

FOOTER = (
    "This message was sent automatically by MailGuardian. Links open the "
    "console, where you sign in; opening a link never releases or changes "
    "anything."
)

# Layout: table-based, with legacy attributes beside the inline styles.
# Desktop Outlook renders mail with the Word engine — it ignores
# max-width, background on <body>, margins and div-based layout — so
# the structure follows the conventions mass-mailers converged on:
# a full-bleed outer table carrying the background, a centered
# fixed-width inner table (the width attribute alone — Odoo's form,
# universally honored), sections as table rows with padding, and
# a bulletproof button (background on the cell, a display:block link
# inside). Studied against Odoo 20's public layouts for the technique;
# every word, color and measurement here is our own. Inline styles
# only — no remote assets, no <style> blocks some clients drop.
#
# Version history: v1 was div-based — fine in browsers, broken in
# Outlook's Word engine. v2 went table-based (studied against Odoo
# 20's public layouts; every word, color and measurement is our own).
# v3 applied the caniemail findings on the v2 previews:
# mso-line-height-rule beside every line-height (Outlook's own
# prescription), bgcolor attributes on every cell with a background
# (some webmails only honor CSS Level 1 color keywords), and no
# word-break (unsupported by a third of clients and buggy in more).
# v4 drops the redundant CSS width declarations on the content table
# — width, max-width and min-width were all the same number, and the
# width attribute alone is the one universally honored source of
# truth. The outbox records the version per sent row (#264).
_VERSION = 4

_TABLE_ATTRS = (
    'role="presentation" border="0" cellpadding="0" cellspacing="0"'
)
# The console's palette — blue as the calm action color, slate for
# text — and the console's type stack where installed (web fonts are
# impossible in mail; clients fall back down the stack).
_FONT_STACK = (
    "'Atkinson Hyperlegible Next', -apple-system, 'Segoe UI', Roboto, "
    "Helvetica, Arial, sans-serif"
)
_CONTENT_WIDTH = 560
_BG = "#f8fafc"  # slate-50, the page and the item cards alike
_TEXT = "#334155"  # slate-700
_TEXT_DARK = "#0f172a"  # slate-900, the title
_TEXT_MUTED = "#64748b"  # slate-500
_BORDER = "#e2e8f0"  # slate-200
_ACTION = "#2563eb"  # blue-600, the button cell background


def _esc(value: Any) -> str:
    """Escape one value for HTML — sender and subject text are hostile."""
    return escape(str(value), quote=True)


def _clean_subject(value: str) -> str:
    """Header-safe subject: collapse all whitespace, newlines first.

    A newline in a subject header is header injection; collapsing
    leaves the words readable and the header intact.
    """
    return " ".join(value.split())


def _fmt_when(value: datetime) -> str:
    """One timestamp format everywhere: UTC, unambiguous, sortable."""
    return as_aware(value).astimezone(UTC).strftime("%d %b %Y at %H:%M UTC")


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or singular + 's')}"


def console_link(settings: Settings, path: str = "/") -> str:
    """A link into the authenticated console.

    Built only from the configured base URL and a static console path;
    message data never enters a URL, so no link can be tokenized or
    aimed at anything but the console.
    """
    return f"{settings.notify_console_url.rstrip('/')}{path}"


# --- Contexts: the producer contract ---------------------------------------
#
# Plain dataclasses with primitive fields, so the outbox (#264) can
# serialize a context, re-render after a restart, and diff renders.


@dataclass
class TestContext:
    """The test message proves the pipe; its content is static."""

    # Not a pytest test class, despite the name.
    __test__ = False


@dataclass
class AccountChangeContext:
    """A password, TOTP, passkey or recovery-code change (#265).

    ``summary`` is the producer's one-line wording of what changed
    ("Your password was changed"); request context follows.
    """

    summary: str
    when: datetime
    ip: str | None = None
    browser: str | None = None


@dataclass
class SignInAlertContext:
    """A lockout or a suspicious sign-in (#266).

    ``summary`` is the producer's wording ("A sign-in from a new
    device", "Sign-in attempts were blocked after too many failures").
    ``account_email`` is the affected account when one is known — a
    lockout is IP-wide, so there it is None and the summary stands
    alone.
    """

    summary: str
    when: datetime = field(default_factory=lambda: datetime.now(UTC))
    account_email: str | None = None
    ip: str | None = None
    browser: str | None = None
    country: str | None = None


@dataclass
class SystemAlertContext:
    """Mail flow or filtering at risk (#267).

    ``title`` and ``impact`` come from the alert state engine's own
    wording — impact answers "is mail affected?" in plain language
    ("Incoming mail is being deferred", "Mail passes without virus
    scanning"). ``related`` carries grouped failures so one root cause
    produces one alert.
    """

    title: str
    impact: str
    state: Literal["started", "reminder", "recovered"] = "started"
    when: datetime = field(default_factory=lambda: datetime.now(UTC))
    related: list[str] = field(default_factory=list)
    reminder_hours: int = 4


@dataclass
class NodeOfflineContext:
    """A fleet node going silent, or coming back (#240)."""

    node: str
    state: Literal["offline", "recovered"]
    when: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_seen: datetime | None = None


@dataclass
class DigestItem:
    """One held message in a digest.

    ``held_because`` carries the signal prose (#239) verbatim — the
    same explanation the console shows. ``expires_in_days`` comes from
    retention (#268); ``message_uuid`` is the console's handle for the
    message detail page.
    """

    sender: str
    subject: str | None = None
    held_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    held_because: str | None = None
    message_uuid: str | None = None
    expires_in_days: int | None = None


@dataclass
class QuarantineDigestContext:
    """The per-user digest (#269).

    ``metadata_level`` follows #261's metadata rule: full detail,
    sender only, or counts only.
    """

    frequency: Literal["daily", "weekly"] = "daily"
    items: list[DigestItem] = field(default_factory=list)
    collapsed_likely_spam: int = 0
    metadata_level: Literal["full", "sender", "counts"] = "full"
    when: datetime = field(default_factory=lambda: datetime.now(UTC))


# --- The shared layout ------------------------------------------------------


@dataclass(frozen=True)
class RenderedNotification:
    """One notification's content, ready for any transport (#262)."""

    notification_class: str
    template_version: int
    subject: str
    text: str
    html: str


def _render_text(title: str, blocks: list[Any], action_label: str, url: str) -> str:
    """Plain text: the same content, no markup, the URL spelled out."""
    lines = [title, ""]
    for kind, content in blocks:
        if kind == "p":
            lines.extend([content, ""])
        elif kind == "list":
            for entry in content:
                first, *rest = entry.split("\n")
                lines.append(f"- {first}")
                lines.extend(f"  {line}" for line in rest)
            lines.append("")
    lines.extend([f"{action_label}: {url}", "", "-" * 40, FOOTER])
    return "\n".join(lines).rstrip() + "\n"


def _html_rows(blocks: list[Any]) -> str:
    """The body blocks as table rows — one row per paragraph, one
    card table per list, spacing via cell padding (never margins)."""
    rows: list[str] = []
    for kind, content in blocks:
        if kind == "p":
            rows.append(
                f'<tr><td style="padding:0 0 16px 0;">{_esc(content)}</td></tr>'
            )
        elif kind == "list":
            cards = ""
            for entry in content:
                cards += (
                    f'<tr><td bgcolor="{_BG}" style="padding:10px 14px;background-color:{_BG};'
                    f'border:1px solid {_BORDER};">'
                    f'{_esc(entry).replace(chr(10), "<br>")}</td></tr>'
                    f'<tr><td style="height:8px;font-size:0;line-height:0;">'
                    f"&nbsp;</td></tr>"
                )
            rows.append(
                f'<tr><td style="padding:0 0 8px 0;">'
                f'<table {_TABLE_ATTRS} width="100%" '
                f'style="width:100%;border-collapse:collapse;">{cards}</table>'
                f"</td></tr>"
            )
    return "".join(rows)


def _render_html(title: str, blocks: list[Any], action_label: str, url: str) -> str:
    """HTML: one shared table layout, inline styles, no remote assets.

    Desktop Outlook renders with the Word engine, so the structure is
    tables all the way down: a full-bleed outer table carries the
    background (Outlook ignores CSS on <body>), a centered fixed-width
    inner table holds the content, sections are rows with padding for
    spacing, and the button is a background-colored cell around a
    display:block link — square corners in Outlook, rounded wherever
    border-radius is understood.
    """
    return f"""<html>
<head><meta http-equiv="Content-Type" content="text/html; charset=UTF-8"></head>
<body style="margin:0;padding:0;">
<table {_TABLE_ATTRS} width="100%" bgcolor="{_BG}" style="width:100%;background-color:{_BG};border-collapse:collapse;">
<tr><td align="center" style="padding:24px 12px;">
<table {_TABLE_ATTRS} width="{_CONTENT_WIDTH}" style="border-collapse:collapse;font-family:{_FONT_STACK};color:{_TEXT};font-size:15px;line-height:1.6;mso-line-height-rule:exactly;">
<tr><td style="padding:0 0 16px 0;font-size:18px;line-height:1.3;mso-line-height-rule:exactly;color:{_TEXT_DARK};font-weight:700;">{_esc(title)}</td></tr>
{_html_rows(blocks)}
<tr><td style="padding:8px 0 0 0;">
<table {_TABLE_ATTRS}>
<tr><td bgcolor="{_ACTION}" style="background-color:{_ACTION};border-radius:6px;">
<a href="{escape(url, quote=True)}" style="display:block;padding:10px 18px;color:#ffffff;text-decoration:none;font-weight:600;">{_esc(action_label)}</a>
</td></tr>
</table>
</td></tr>
<tr><td style="padding:8px 0 0 0;font-size:13px;color:{_TEXT_MUTED};">{escape(url, quote=True)}</td></tr>
<tr><td style="padding:16px 0 0 0;font-size:0;line-height:0;">&nbsp;</td></tr>
<tr><td height="1" bgcolor="{_BORDER}" style="height:1px;font-size:0;line-height:0;background-color:{_BORDER};">&nbsp;</td></tr>
<tr><td style="padding:16px 0 0 0;font-size:12px;color:{_TEXT_MUTED};line-height:1.5;mso-line-height-rule:exactly;">{_esc(FOOTER)}</td></tr>
</table>
</td></tr>
</table>
</body>
</html>"""


def _layout(
    *,
    subject: str,
    title: str,
    blocks: list[Any],
    action_label: str,
    action_path: str,
    settings: Settings,
    notification_class: str,
    template_version: int,
) -> RenderedNotification:
    url = console_link(settings, action_path)
    subject = _clean_subject(subject)
    return RenderedNotification(
        notification_class=notification_class,
        template_version=template_version,
        subject=subject,
        text=_render_text(title, blocks, action_label, url),
        html=_render_html(title, blocks, action_label, url),
    )


# --- Per-class renderers -----------------------------------------------------

def _render_test(_context: TestContext, settings: Settings) -> RenderedNotification:
    return _layout(
        subject=f"{SUBJECT_PREFIX}test message",
        title="This is a test message",
        blocks=[("p", "If you can read this, the delivery transport works.")],
        action_label="Open the console",
        action_path="/",
        settings=settings,
        notification_class="test.message",
        template_version=_VERSION,
    )


def _render_account_change(
    context: AccountChangeContext, settings: Settings
) -> RenderedNotification:
    where = ", ".join(
        part
        for part in (
            context.browser and f"browser: {context.browser}",
            context.ip and f"address: {context.ip}",
        )
        if part
    )
    blocks = [
        ("p", f"{context.summary}, on {_fmt_when(context.when)}."),
    ]
    if where:
        blocks.append(("p", f"From {where}."))
    blocks.append(
        (
            "p",
            "If you made this change, there is nothing to do. If you did "
            "not, sign in and change your password, then review the "
            "security settings on your account.",
        )
    )
    return _layout(
        subject=f"{SUBJECT_PREFIX}{context.summary}",
        title=context.summary,
        blocks=blocks,
        action_label="Review your account security",
        action_path="/account",
        settings=settings,
        notification_class="security.account_change",
        template_version=_VERSION,
    )


def _render_signin_alert(
    context: SignInAlertContext, settings: Settings
) -> RenderedNotification:
    where = ", ".join(
        part
        for part in (
            context.ip and f"address: {context.ip}",
            context.country and f"country: {context.country}",
            context.browser and f"browser: {context.browser}",
        )
        if part
    )
    target = f" for {context.account_email}" if context.account_email else ""
    blocks = [("p", f"{context.summary}{target}.")]
    if where:
        blocks.append(("p", f"From {where}."))
    blocks.append(
        (
            "p",
            "If this was you, there is nothing to do. If it was not, sign "
            "in and change your password.",
        )
    )
    return _layout(
        subject=f"{SUBJECT_PREFIX}{context.summary}",
        title=context.summary,
        blocks=blocks,
        action_label="Review your account security",
        action_path="/account",
        settings=settings,
        notification_class="security.signin_alert",
        template_version=_VERSION,
    )


def _render_system_alert(
    context: SystemAlertContext, settings: Settings
) -> RenderedNotification:
    if context.state == "recovered":
        headline = f"{context.title} — recovered"
        happened = f"{context.title} recovered at {_fmt_when(context.when)}."
        todo = "No action needed — this notice confirms the problem cleared."
    elif context.state == "reminder":
        headline = f"Still at risk — {context.title}"
        happened = (
            f"{context.title} is still unresolved as of {_fmt_when(context.when)}."
        )
        todo = (
            "Open the console to acknowledge or snooze this alert. Until it "
            f"clears, this reminder repeats every {context.reminder_hours} hours."
        )
    else:
        headline = context.title
        happened = f"{context.title}, starting {_fmt_when(context.when)}."
        todo = (
            "Open the console to see the details and acknowledge or snooze "
            f"this alert. Until it clears, this reminder repeats every "
            f"{context.reminder_hours} hours."
        )
    blocks = [
        ("p", happened),
    ]
    if context.related:
        blocks.append(("p", "Also affected: " + "; ".join(context.related) + "."))
    blocks.extend(
        [
            ("p", context.impact),
            ("p", todo),
        ]
    )
    return _layout(
        subject=f"{SUBJECT_PREFIX}{headline}",
        title=headline,
        blocks=blocks,
        action_label="Open the dashboard",
        action_path="/",
        settings=settings,
        notification_class="system.alert",
        template_version=_VERSION,
    )


def _render_node_offline(
    context: NodeOfflineContext, settings: Settings
) -> RenderedNotification:
    if context.state == "recovered":
        headline = f"Node {context.node} is back online"
        happened = f"{context.node} started reporting again at {_fmt_when(context.when)}."
        impact = "Mail handled by this node should be flowing again."
        todo = "No action needed."
    else:
        headline = f"Node {context.node} is offline"
        happened = f"{context.node} has not been heard from for about five minutes, as of {_fmt_when(context.when)}."
        if context.last_seen:
            happened += f" Last report: {_fmt_when(context.last_seen)}."
        impact = "Mail handled by this node may stop flowing until it returns."
        todo = "Open the console to check the node's queue and services."
    return _layout(
        subject=f"{SUBJECT_PREFIX}{headline}",
        title=headline,
        blocks=[("p", happened), ("p", impact), ("p", todo)],
        action_label="Open the dashboard",
        action_path="/",
        settings=settings,
        notification_class="node.offline",
        template_version=_VERSION,
    )


def _digest_item_lines(
    item: DigestItem, level: Literal["full", "sender", "counts"]
) -> str:
    lines = [f"From: {item.sender}"]
    if level == "full" and item.subject:
        lines.append(f"Subject: {item.subject}")
    lines.append(f"Held: {_fmt_when(item.held_at)}")
    if item.held_because and level != "counts":
        # The signal prose verbatim — the same words the console shows.
        lines.append(f"Held because: {item.held_because}")
    if item.expires_in_days is not None:
        lines.append(f"Deleted in: {_plural(item.expires_in_days, 'day')}")
    return "\n".join(lines)


def _render_digest(
    context: QuarantineDigestContext, settings: Settings
) -> RenderedNotification:
    held = len(context.items) + context.collapsed_likely_spam
    count_word = _plural(held, "message", "messages")
    if held:
        subject = f"{SUBJECT_PREFIX}{count_word} held for you"
    else:  # pragma: no cover — #269 never sends an empty digest
        subject = f"{SUBJECT_PREFIX}quarantine digest"

    blocks: list[Any] = []
    if context.metadata_level == "counts":
        blocks.append(("p", f"{count_word} are waiting in quarantine."))
    else:
        blocks.append(
            (
                "p",
                f"Your {context.frequency} quarantine digest: "
                f"{count_word} are being held.",
            )
        )
        entries = [
            _digest_item_lines(item, context.metadata_level)
            for item in context.items
        ]
        if entries:
            blocks.append(("list", entries))
        if context.collapsed_likely_spam:
            blocks.append(
                (
                    "p",
                    "Plus "
                    + _plural(
                        context.collapsed_likely_spam, "further message", "further messages"
                    )
                    + " held as likely spam — they are in the console's "
                    "quarantine list.",
                )
            )
    blocks.append(
        (
            "p",
            "Sign in to review them. Releasing a message happens in the "
            "console, behind a confirmation step — links in this email never "
            "release anything.",
        )
    )
    return _layout(
        subject=subject,
        title=f"{count_word.capitalize()} held for you",
        blocks=blocks,
        action_label="Review held messages",
        action_path="/quarantine",
        settings=settings,
        notification_class="quarantine.digest",
        template_version=_VERSION,
    )


_RENDERERS: dict[
    str, Callable[[Any, Settings], RenderedNotification]
] = {
    "test.message": _render_test,
    "security.account_change": _render_account_change,
    "security.signin_alert": _render_signin_alert,
    "system.alert": _render_system_alert,
    "node.offline": _render_node_offline,
    "quarantine.digest": _render_digest,
}

# The context type each class accepts — producers get a clear contract
# error instead of a rendering crash on mismatched data.
_CONTEXT_TYPES: dict[str, type] = {
    "test.message": TestContext,
    "security.account_change": AccountChangeContext,
    "security.signin_alert": SignInAlertContext,
    "system.alert": SystemAlertContext,
    "node.offline": NodeOfflineContext,
    "quarantine.digest": QuarantineDigestContext,
}


def render_notification(
    key: str, context: Any, settings: Settings
) -> RenderedNotification:
    """Render one catalogue class from its typed context.

    Raises :class:`KeyError` for a class outside the catalogue and
    :class:`TypeError` when the context does not match the class —
    both are producer bugs, not delivery failures.
    """
    if key not in CATALOGUE_BY_KEY:
        raise KeyError(f"Unknown notification class: {key}")
    expected = _CONTEXT_TYPES[key]
    if not isinstance(context, expected):
        raise TypeError(
            f"{key} expects a {expected.__name__}, "
            f"got {type(context).__name__}"
        )
    return _RENDERERS[key](context, settings)


def build_outbound_message(
    key: str,
    context: Any,
    recipients: list[str],
    settings: Settings,
) -> outbound.OutboundMessage:
    """Render one catalogue class into a message the transport layer sends.

    Sender identity comes from configuration (#263): the same
    ``MG_NOTIFY_FROM`` / ``MG_NOTIFY_REPLY_TO`` every transport uses.
    """
    rendered = render_notification(key, context, settings)
    return outbound.OutboundMessage(
        subject=rendered.subject,
        text=rendered.text,
        html=rendered.html,
        recipients=list(recipients),
        sender=settings.notify_from or None,
        reply_to=settings.notify_reply_to,
    )


def build_test_outbound(
    recipient: str,
    settings: Settings,
    *,
    subject: str | None = None,
    text: str | None = None,
) -> outbound.OutboundMessage:
    """The message behind `mgctl notify test` and the console's button.

    The default content is the ``test.message`` template; the operator
    may override subject and text, and an overridden text gets a plain
    escaped HTML rendering so the two bodies always agree.
    """
    message = build_outbound_message("test.message", TestContext(), [recipient], settings)
    if subject is not None:
        message.subject = _clean_subject(subject)
    if text is not None:
        message.text = text
        message.html = (
            f'<table {_TABLE_ATTRS} width="{_CONTENT_WIDTH}" '
            f'style="border-collapse:collapse;'
            f'font-family:{_FONT_STACK};color:{_TEXT};font-size:15px;'
            f'line-height:1.6;">'
            + "".join(
                f'<tr><td style="padding:0 0 16px 0;">{_esc(paragraph)}</td></tr>'
                for paragraph in re.split(r"\n\s*\n", text)
                if paragraph
            )
            + "</table>"
        )
    return message
