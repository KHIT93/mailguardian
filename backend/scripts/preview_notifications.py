"""Preview-send every notification template with sample data (#261–#269).

A development utility: renders each catalogue class — and its notable
variants — with recognizable sample data (the demo corpus senders and
the signals' own prose, the same words the console shows) and sends it
straight through the configured transport (#262), bypassing the
outbox, so the mail lands immediately in whatever test sink the .env
points at (Mailpit, mailhog, a real mailbox). Nothing is audited,
queued or deduplicated — this is the visual/client-compatibility
check, not the real pipeline.

Each variant goes to its own sub-addressed recipient
(``preview+<variant>@example.org``) so the sink can filter them apart;
``--to`` sends everything to one address instead.

Usage (from ``backend/``):

    uv run python scripts/preview_notifications.py             # send all
    uv run python scripts/preview_notifications.py --render    # print, don't send
    uv run python scripts/preview_notifications.py --only quarantine.digest
    uv run python scripts/preview_notifications.py --to you@example.org
"""

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from typing import Any

from mailguardian.config import get_settings
from mailguardian.services import outbound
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
)

WHEN = datetime(2026, 12, 30, 9, 41, tzinfo=UTC)

# The demo corpus's own senders and the signals' own prose — what an
# operator who knows the seed data will recognize at a glance.
FIRST_CONTACT = (
    "This is the first message from paypa1-alerts@lookalike.example to "
    "this domain — no history to vouch for it."
)
AUTH_CONFLICT = (
    "SPF, DKIM and DMARC all verify this message, yet the sender has "
    "never written here before — the shape of a spoofed or newly "
    "compromised mailbox."
)
VOLUME_BURST = "27 messages in the last hour — about 9× this sender's usual pace."

DIGEST_ITEMS = [
    DigestItem(
        sender="paypa1-alerts@lookalike.example",
        subject="Urgent: verify your PayPal account now!!!",
        held_at=datetime(2026, 12, 30, 8, 15, tzinfo=UTC),
        held_because=FIRST_CONTACT,
        expires_in_days=6,
    ),
    DigestItem(
        sender="security@trusted-bank.example",
        subject="Your account was accessed from a new device",
        held_at=datetime(2026, 12, 29, 21, 3, tzinfo=UTC),
        held_because=AUTH_CONFLICT,
        expires_in_days=5,
    ),
    DigestItem(
        sender="newsletter@corner-shop.example",
        subject="Weekend offers — 30% off everything",
        held_at=datetime(2026, 12, 30, 7, 40, tzinfo=UTC),
        held_because=VOLUME_BURST,
        expires_in_days=7,
    ),
]

# One row per preview variant: (slug, catalogue key, context).
VARIANTS: list[tuple[str, str, Any]] = [
    ("test", "test.message", TestContext()),
    (
        "account-change",
        "security.account_change",
        AccountChangeContext(
            summary="Your password was changed",
            when=WHEN,
            ip="203.0.113.7",
            browser="Firefox on Linux",
        ),
    ),
    (
        "signin-new-device",
        "security.signin_alert",
        SignInAlertContext(
            summary="A sign-in from a new device",
            when=WHEN,
            account_email="alice@example.org",
            ip="198.51.100.9",
            country="DE",
            browser="Edge on Windows",
        ),
    ),
    (
        "signin-lockout",
        "security.signin_alert",
        SignInAlertContext(
            summary=(
                "Sign-in attempts from 198.51.100.9 were blocked after "
                "10 failed attempts"
            ),
            when=WHEN,
            ip="198.51.100.9",
        ),
    ),
    (
        "alert-started",
        "system.alert",
        SystemAlertContext(
            title="Postfix is not running",
            impact="Incoming and outgoing mail is stopped.",
            state="started",
            when=WHEN,
            related=["Redis is not running"],
        ),
    ),
    (
        "alert-reminder",
        "system.alert",
        SystemAlertContext(
            title="Postfix is not running",
            impact="Incoming and outgoing mail is stopped.",
            state="reminder",
            when=WHEN,
        ),
    ),
    (
        "alert-recovered",
        "system.alert",
        SystemAlertContext(
            title="Postfix is not running",
            impact="Incoming and outgoing mail is stopped.",
            state="recovered",
            when=WHEN,
        ),
    ),
    (
        "node-offline",
        "node.offline",
        NodeOfflineContext(
            node="mail-2",
            state="offline",
            when=WHEN,
            last_seen=datetime(2026, 12, 30, 9, 33, tzinfo=UTC),
        ),
    ),
    (
        "node-recovered",
        "node.offline",
        NodeOfflineContext(node="mail-2", state="recovered", when=WHEN),
    ),
    (
        "digest-full",
        "quarantine.digest",
        QuarantineDigestContext(
            frequency="daily",
            items=DIGEST_ITEMS,
            collapsed_likely_spam=12,
            metadata_level="full",
            when=WHEN,
        ),
    ),
    (
        "digest-senders",
        "quarantine.digest",
        QuarantineDigestContext(
            frequency="weekly",
            items=DIGEST_ITEMS,
            collapsed_likely_spam=12,
            metadata_level="sender",
            when=WHEN,
        ),
    ),
    (
        "digest-counts",
        "quarantine.digest",
        QuarantineDigestContext(
            frequency="daily",
            items=DIGEST_ITEMS,
            collapsed_likely_spam=12,
            metadata_level="counts",
            when=WHEN,
        ),
    ),
]


async def main() -> int:
    parser = argparse.ArgumentParser(
        description="Preview-send every notification template (#261–#269)."
    )
    parser.add_argument(
        "--to",
        default=None,
        help="Send every variant to one address (default: preview+<variant>@example.org)",
    )
    parser.add_argument(
        "--only",
        default=None,
        help="Only variants whose catalogue key matches (e.g. quarantine.digest)",
    )
    parser.add_argument(
        "--render",
        action="store_true",
        help="Print the rendered subject/text/html instead of sending",
    )
    args = parser.parse_args()

    settings = get_settings()
    variants = [
        (slug, key, context)
        for slug, key, context in VARIANTS
        if args.only is None or args.only == key
    ]
    unknown = [key for key in (args.only,) if key and key not in CATALOGUE_BY_KEY]
    if unknown:
        parser.error(f"Unknown notification class: {', '.join(unknown)}")

    print(f"Transport: {settings.notify_transport} | From: {settings.notify_from or '(unset)'}")
    if not settings.notify_from:
        print("No sender identity — set MG_NOTIFY_FROM. Nothing can send.", file=sys.stderr)
        return 2

    failures = 0
    for slug, key, context in variants:
        recipient = args.to or f"preview+{slug}@example.org"
        # Render through the template layer, then deliver directly.
        message = build_outbound_message(key, context, [recipient], settings)
        if args.render:
            print("=" * 70)
            print(f"[{key}] → {recipient}")
            print(f"Subject: {message.subject}")
            print("-" * 70)
            print(message.text)
            print("-" * 70)
            print(message.html or "(no html)")
            continue
        try:
            transport = await outbound.send_notification(settings, message)
        except outbound.OutboundError as exc:
            failures += 1
            print(f"✘ [{key}] → {recipient}: {exc}", file=sys.stderr)
            continue
        print(f"✓ [{key}] → {recipient} via {transport}: {message.subject}")

    if args.render:
        print("=" * 70)
        print(f"Rendered {len(variants)} variant(s); nothing was sent.")
        return 0
    if failures:
        print(f"{failures} of {len(variants)} sends failed.", file=sys.stderr)
        return 1
    print(f"Sent {len(variants)} preview mail(s). Open the sink and check them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
