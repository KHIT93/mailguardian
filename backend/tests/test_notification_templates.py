"""Notification template tests (#263).

Every catalogue class renders subject, text and HTML from one shared
layout; awkward data renders inert; no remote asset is ever
referenced; links point only into the authenticated console.
"""

import re
from datetime import UTC, datetime
from typing import Any

import pytest

from mailguardian.config import Settings
from mailguardian.services.notification_defs import CATALOGUE_BY_KEY
from mailguardian.services.notification_templates import (
    AccountChangeContext,
    DigestItem,
    NodeOfflineContext,
    QuarantineDigestContext,
    SignInAlertContext,
    SystemAlertContext,
    TestContext,
    build_outbound_message,
    build_test_outbound,
    render_notification,
)

WHEN = datetime(2026, 12, 29, 14, 3, tzinfo=UTC)
CONSOLE = "https://mail.example.org"


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "notify_from": "MailGuardian <mailguardian@example.org>",
        "notify_reply_to": "postmaster@example.org",
        "notify_console_url": CONSOLE,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def sample_context(key: str) -> Any:
    """One realistic context per class, hostile where mail data appears."""
    samples: dict[str, Any] = {
        "test.message": TestContext(),
        "security.account_change": AccountChangeContext(
            summary="Your password was changed",
            when=WHEN,
            ip="203.0.113.7",
            browser="Firefox on Linux",
        ),
        "security.signin_alert": SignInAlertContext(
            account_email="alice@example.org",
            summary="A sign-in from a new device",
            when=WHEN,
            ip="203.0.113.7",
            browser="Firefox on Linux",
            country="Germany",
        ),
        "system.alert": SystemAlertContext(
            title="Rspamd is not running",
            impact="Incoming mail is deferred until filtering returns.",
            state="started",
            when=WHEN,
            related=["Redis is not running"],
        ),
        "node.offline": NodeOfflineContext(
            node="mail-2",
            state="offline",
            when=WHEN,
            last_seen=WHEN,
        ),
        "quarantine.digest": QuarantineDigestContext(
            frequency="weekly",
            items=[
                DigestItem(
                    sender='"Support" <no-reply@paypa1.example>',
                    subject="Urgent: verify your account now!!!",
                    held_at=WHEN,
                    held_because=(
                        "This is the first message from no-reply@paypa1.example "
                        "to this domain — no history to vouch for it."
                    ),
                    message_uuid="9d5d5b5e-51b6-4f47-93a5-8b7ba4e2f1b0",
                    expires_in_days=7,
                )
            ],
            collapsed_likely_spam=12,
        ),
    }
    return samples[key]


@pytest.fixture(name="settings")
def settings_fixture() -> Settings:
    return make_settings()


@pytest.mark.parametrize("key", sorted(CATALOGUE_BY_KEY))
def test_every_catalogue_class_renders_text_and_html(
    key: str, settings: Settings
) -> None:
    rendered = render_notification(key, sample_context(key), settings)

    assert rendered.notification_class == key
    assert rendered.template_version >= 1
    # Subject carries the product name and stays header-safe.
    assert rendered.subject.startswith("MailGuardian: ")
    assert "\n" not in rendered.subject and "\r" not in rendered.subject
    # Both bodies from the same context: the title and the action URL
    # appear in each, and the footer states the link policy.
    assert rendered.text.strip()
    assert rendered.html.strip()
    assert CONSOLE in rendered.text
    assert CONSOLE in rendered.html
    assert "never releases" in rendered.text.lower()


@pytest.mark.parametrize("key", sorted(CATALOGUE_BY_KEY))
def test_no_remote_assets_and_console_only_links(
    key: str, settings: Settings
) -> None:
    rendered = render_notification(key, sample_context(key), settings)

    # No images at all — no logos to fetch, no tracking pixels.
    assert "<img" not in rendered.html
    # Every URL is the console base URL; nothing else is referenced.
    urls = re.findall(r'https?://[^"\'<>\s]+', rendered.html)
    assert urls, "the action URL must be visible in the HTML"
    assert all(url.startswith(CONSOLE) for url in urls)
    # Links are plain console paths — no query strings, so no
    # tokenized links and nothing a scanner's visit could change.
    for url in urls:
        assert "?" not in url and "=" not in url


@pytest.mark.parametrize("key", sorted(CATALOGUE_BY_KEY))
def test_links_survive_the_sign_in_redirect(key: str) -> None:
    # A link is the console path itself; the console's auth middleware
    # redirects an unauthenticated visit to /login with the target
    # remembered (#252), so the link is valid signed in or not.
    rendered = render_notification(key, sample_context(key), make_settings())
    assert f"{CONSOLE}/" in rendered.html


def test_hostile_data_renders_inert(settings: Settings) -> None:
    hostile = QuarantineDigestContext(
        items=[
            DigestItem(
                sender='<script>alert("x")</script>@evil.example',
                subject="«Réinitialiser» — \u202egod emoji \U0001f511 \n\nBcc: victim@example.org",
                held_at=WHEN,
                held_because="<b>bold</b> prose & «quotes»",
            )
        ],
    )

    rendered = render_notification("quarantine.digest", hostile, settings)

    # HTML: escaped, never raw, and never a link.
    assert "<script>" not in rendered.html
    assert "&lt;script&gt;" in rendered.html
    assert "Bcc:" in rendered.html  # inert text, not a header
    assert rendered.html.count('<a href="') == 1  # only the console action
    # Text: plain by construction — the hostile words appear verbatim
    # and harmlessly, which is exactly what plain text is for.
    assert "<script>" in rendered.text
    # Subject: whitespace-collapsed, injection-safe.
    assert "\n" not in rendered.subject


def test_subject_header_injection_is_collapsed(settings: Settings) -> None:
    context = SystemAlertContext(
        title="Rspamd is down\nBcc: victim@example.org",
        impact="Mail is deferred.",
        when=WHEN,
    )

    rendered = render_notification("system.alert", context, settings)

    assert "\n" not in rendered.subject
    assert "Bcc:" in rendered.subject  # defused: it is just words now
    assert rendered.subject == "MailGuardian: Rspamd is down Bcc: victim@example.org"


def test_digest_metadata_levels(settings: Settings) -> None:
    context = QuarantineDigestContext(items=[sample_digest_item()])
    full = render_notification("quarantine.digest", context, settings)
    sender_only = render_notification(
        "quarantine.digest",
        QuarantineDigestContext(
            items=[sample_digest_item()], metadata_level="sender"
        ),
        settings,
    )
    counts_only = render_notification(
        "quarantine.digest",
        QuarantineDigestContext(
            items=[sample_digest_item()], metadata_level="counts"
        ),
        settings,
    )

    assert "Subject: Urgent: verify" in full.text
    assert "Held because: first message" in full.text
    assert "Deleted in: 7 days" in full.text
    # Sender only: the subject line is withheld, the reason stays.
    assert "Subject:" not in sender_only.text
    assert "From:" in sender_only.text
    assert "Held because:" in sender_only.text
    # Counts only: neither senders nor subjects appear.
    assert "From:" not in counts_only.text
    assert "Subject:" not in counts_only.text


def sample_digest_item() -> DigestItem:
    return DigestItem(
        sender="no-reply@paypa1.example",
        subject="Urgent: verify your account now!!!",
        held_at=WHEN,
        held_because="first message from this sender — no history to vouch for it",
        expires_in_days=7,
    )


def test_digest_reuses_the_signal_prose(settings: Settings) -> None:
    prose = (
        "SPF, DKIM and DMARC all verify this message, yet the sender has "
        "never written here before."
    )
    context = QuarantineDigestContext(items=[DigestItem(sender="x@example.org", held_because=prose)])

    rendered = render_notification("quarantine.digest", context, settings)

    assert prose in rendered.text
    assert prose in rendered.html


def test_system_alert_states_word_themselves(settings: Settings) -> None:
    def render(state: str) -> Any:
        return render_notification(
            "system.alert",
            SystemAlertContext(
                title="Postfix is not running",
                impact="Incoming mail is stopped.",
                state=state,  # type: ignore[arg-type]
                when=WHEN,
            ),
            settings,
        )

    started, reminder, recovered = (render(s) for s in ("started", "reminder", "recovered"))

    assert started.subject == "MailGuardian: Postfix is not running"
    assert "repeats every 4 hours" in started.text
    assert reminder.subject == "MailGuardian: Still at risk — Postfix is not running"
    assert recovered.subject == "MailGuardian: Postfix is not running — recovered"
    assert "No action needed" in recovered.text


def test_unknown_class_and_wrong_context_are_producer_errors(
    settings: Settings,
) -> None:
    with pytest.raises(KeyError, match="no-such-class"):
        render_notification("no-such-class", TestContext(), settings)
    with pytest.raises(TypeError, match="expects a SystemAlertContext"):
        render_notification("system.alert", TestContext(), settings)


def test_outbound_message_carries_the_sender_identity(settings: Settings) -> None:
    message = build_outbound_message(
        "security.account_change",
        sample_context("security.account_change"),
        ["alice@example.org"],
        settings,
    )

    assert message.subject.startswith("MailGuardian: ")
    assert message.recipients == ["alice@example.org"]
    # Identity from configuration, for every transport alike (#263).
    assert message.sender == settings.notify_from
    assert message.reply_to == settings.notify_reply_to


def test_test_message_renders_through_the_shared_layout() -> None:
    settings = make_settings()
    message = build_test_outbound("alice@example.org", settings)

    assert message.subject == "MailGuardian: test message"
    assert "delivery transport works" in message.text
    assert f"{CONSOLE}/" in message.html
    assert message.html is not None and "<table" in message.html


@pytest.mark.parametrize("key", sorted(CATALOGUE_BY_KEY))
def test_the_layout_survives_desktop_outlook(key: str, settings: Settings) -> None:
    """The Word engine ignores divs, max-width, margins and body CSS.

    The layout is tables all the way down: presentation tables with
    legacy attributes, a fixed width attribute on the content table,
    spacing through cell padding, and the button's color on the cell
    (bgcolor) rather than the link.
    """
    rendered = render_notification(key, sample_context(key), settings)

    assert "<div" not in rendered.html
    assert "<h1" not in rendered.html
    # No margin-based spacing anywhere except the body reset, which
    # Outlook ignores anyway and modern clients need.
    body_reset = '<body style="margin:0;padding:0;">'
    assert "margin:" not in rendered.html.replace(body_reset, "")
    assert rendered.html.count('role="presentation"') >= 3
    assert 'width="560"' in rendered.html
    # The bulletproof button: background on the cell, a block link.
    assert 'bgcolor="#2563eb"' in rendered.html
    assert 'display:block;padding:10px 18px' in rendered.html
    # v3, from the caniemail findings: Outlook's line-height fix, and
    # bgcolor attributes beside every CSS background for the webmails
    # that only honor CSS Level 1 color keywords.
    assert "mso-line-height-rule:exactly" in rendered.html
    assert 'bgcolor="#f8fafc"' in rendered.html or 'bgcolor="#e2e8f0"' in rendered.html
    # word-break is unsupported by a third of clients and buggy in
    # more — the URLs are short enough to never need it.
    assert "word-break" not in rendered.html
    # v4: the content table's width comes from the attribute alone;
    # CSS width, max-width and min-width were the same number, and
    # max-width/min-width carried not-supported entries.
    assert "max-width" not in rendered.html
    assert "min-width" not in rendered.html


def test_test_message_overrides_keep_the_bodies_agreeing() -> None:
    settings = make_settings()
    message = build_test_outbound(
        "alice@example.org",
        settings,
        subject="Ping",
        text="Line one.\n\nLine two <b>bold</b>.",
    )

    assert message.subject == "Ping"
    assert message.text == "Line one.\n\nLine two <b>bold</b>."
    # The overridden text gets its own escaped HTML rendering.
    assert "&lt;b&gt;bold&lt;/b&gt;" in message.html
    assert "<b>bold</b>" not in message.html
