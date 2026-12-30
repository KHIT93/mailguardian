"""Demo data seeding for console work (GLOSSARY: Message, Verdict).

The awkward cases are the point (#253): messages with long subjects,
empty senders, lookalike domains, unicode, unscanned mail, released
quarantine, learned marks, transport entries and stored EML files — so
UI work does not wait for the milter (#222). Since #238 the seed also
builds signal-awkward traffic (first-contact senders, a volume burst,
a fully authenticated stranger) and runs the real Signal Engine over
it, so the signals panel (#239) has honest content. Development
tooling only; never run against a production database.
"""

import random
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian import __version__
from mailguardian.config import Settings
from mailguardian.models import (
    Domain,
    ListEntry,
    Message,
    MessageScanReport,
    MessageTransportEntry,
    Node,
    NodeCommand,
    User,
    UserDomain,
)
from mailguardian.security import hash_password
from mailguardian.services import (
    ingestion,
    signal_defs,  # noqa: F401 — imports register the MVP signals
    signals,
)
from mailguardian.services.rspamd import (
    RspamdActionThreshold,
    RspamdCheckResult,
    RspamdSymbol,
)
from mailguardian.utils import utcnow

# Fixed credentials for the seeded demo users — dev only.
DEMO_PASSWORD = "mailguardian-demo"

DEMO_DOMAINS = ("demo.example", "partner.example")

# A week of senders to scatter across the seeded messages.
_SENDERS = (
    "friend@example.net",
    "colleague@corp.example",
    "newsletter@shop.example",
    "boss@demo.example",
    "stranger@unknown.example",
    "paypa1-alerts@lookalike.example",
    "support@rnicrosoft.example",
)

_SYMBOLS = (
    ("BAYES_SPAM", 4.0, "Learned as spam"),
    ("BAYES_HAM", -2.0, "Learned as ham"),
    ("RBL_SPAMHAUS", 2.5, "Listed on Spamhaus"),
    ("SPF_ALLOW", -1.2, "SPF passed"),
    ("DKIM_ALLOW", -0.8, "DKIM signature verified"),
    ("MX_MISSING", 1.5, "No MX record for sender domain"),
    ("FUZZY_DENIED", 6.0, "Fuzzy hash matched known spam"),
    ("DATE_IN_PAST", 1.0, "Date header far in the past"),
)

_VERDICTS = ("deliver", "add_header", "quarantine", "reject")
# Scores that sit around the classic Rspamd thresholds so the score
# ruler on the detail view is meaningful.
_SCORES = {
    "deliver": (-2.5, 5.4),
    "add_header": (6.2, 8.8),
    "quarantine": (9.5, 14.4),
    "reject": (15.5, 23.0),
}

# --- the signal-awkward cast (#238) ---------------------------------------
# A calm regular with a week of history, an alert sender that bursts,
# a brand-new correspondent and a fully authenticated stranger whose
# mail Rspamd happily delivered and the signals quarantined.
CALM_SENDER = "regular@corp.example"
BURST_SENDER = "alerts@flood.example"
NEW_SENDER = "newcomer@first-contact.example"
AUTH_STRANGER = "security@trusted-bank.example"

# The full pass set auth-conflict reads (see signal_defs).
AUTH_PASS_SYMBOLS = {
    "SPF_ALLOW": RspamdSymbol(name="SPF_ALLOW", score=-0.2, description="SPF passed"),
    "DKIM_ALLOW": RspamdSymbol(
        name="DKIM_ALLOW", score=-0.2, description="DKIM signature verified"
    ),
    "DMARC_POLICY_ALLOW": RspamdSymbol(
        name="DMARC_POLICY_ALLOW", score=-0.5, description="DMARC policy passed"
    ),
}


class _DemoThresholds:
    """A stand-in controller worker for the seed's state maintenance.

    Reports the demo metric (add header 4.0, quarantine 5.0, reject
    15.0) so the threshold snapshot matches the story the escalated
    flagship message tells: Rspamd scored it 3.0, the signals added
    2.0, and 5.0 crosses the quarantine line.
    """

    async def action_thresholds(self) -> list[RspamdActionThreshold]:
        return [
            RspamdActionThreshold(action="add header", value=4.0),
            RspamdActionThreshold(action="quarantine", value=5.0),
            RspamdActionThreshold(action="reject", value=15.0),
        ]

    async def aclose(self) -> None:
        return None

_LONG_SUBJECT = (
    "Re: Re: Fwd: urgent — the quarterly budget review attachment you "
    "requested in our last call has been updated by finance, please review "
    "before the end of the business day and confirm receipt of this message "
    "at your earliest possible convenience, many thanks in advance"
) + "!" * 80

_UNICODE_SUBJECT = (
    "Quarterly report — 東京支社からの報告 📊 بيانات الربع الأول "
    "— see attachment №7"
)


@dataclass
class SeedSummary:
    """What seed_demo_data created."""

    messages: int
    stored: int
    domains: int
    users: int
    signals: int = 0


def _demo_raw(subject: str, sender: str | None, body: str) -> bytes:
    headers = f"Subject: {subject}\r\n"
    if sender:
        headers += f"From: {sender}\r\n"
    html = (
        "<html><body><h1>MailGuardian demo</h1>"
        f"<p>{body}</p>"
        "<a href='https://demo.example/link'>a link</a></body></html>"
    )
    return (
        f"{headers}Content-Type: text/html; charset=utf-8\r\n\r\n{html}\r\n".encode()
    )


def demo_received_headers(variant: int) -> list[tuple[str, str]]:
    """Received chains in the seeder's awkward-corpus style (#260).

    Returned newest-first, as they sit in a captured message: IPv6 and
    ``IPv6:``-prefixed literals, IPs hidden in comments or parenthesized
    forward chains, missing rDNS, malformed entries, HELO names that lie,
    internal hops and a few real public addresses for GeoIP demoing.
    """
    cases = [
        # Standard IPv4 origin behind an internal relay.
        [
            "from relay.upstream.example (relay.upstream.example [81.2.69.160]) "
            "by mx.demo.example (Postfix) with ESMTPS id DEMO0; "
            "Sat, 26 Dec 2026 10:02:00 +0000 (UTC)",
            "from workstation.corp.example (workstation.corp.example [192.168.1.20]) "
            "by relay.upstream.example (Postfix) with ESMTPS; "
            "Sat, 26 Dec 2026 10:01:00 +0000 (UTC)",
        ],
        # IPv6 literal with the IPv6: prefix and a missing rDNS hop.
        [
            "from edge.sender.example ([IPv6:2001:4860:4860::8888]) "
            "by mx.demo.example (Postfix) with ESMTPS id DEMO1; "
            "Sat, 26 Dec 2026 10:03:00 +0000 (UTC)",
            "from [IPv6:2001:4860:4860::8888] by edge.sender.example "
            "with ESMTP id ABCD; Sat, 26 Dec 2026 10:02:00 +0000 (UTC)",
        ],
        # qmail-style comments and a parenthesized forward chain.
        [
            "from unknown (HELO mail.sender.example) "
            "(unknown [89.160.20.112]) (forwarded via [10.0.0.7]) "
            "by mx.demo.example with ESMTP; Sat, 26 Dec 2026 10:04:00 +0000 (UTC)",
        ],
        # Missing rDNS with a bare address literal.
        [
            "from [216.160.83.56] by mx.demo.example (Postfix) "
            "with ESMTP id DEMO3; Sun, 27 Dec 2026 08:05:00 +0000 (UTC)",
        ],
        # HELO name that lies: the claimed host differs from the rDNS slot.
        [
            "from trusted-bank.example (unknown [175.16.199.177]) "
            "by mx.demo.example (Postfix) with ESMTPS id DEMO4; "
            "Sat, 26 Dec 2026 10:05:00 +0000 (UTC)",
        ],
        # A malformed hop beneath a valid one.
        [
            "from mail.forwarder.example (mail.forwarder.example [2.125.160.216]) "
            "by mx.demo.example with ESMTP id DEMO5; "
            "Sat, 26 Dec 2026 10:06:00 +0000 (UTC)",
            "this line is not a valid Received header at all",
        ],
        # Internal-only hop with an unparseable date.
        [
            "from intranet.example (intranet.example [10.20.30.40]) "
            "by mx.demo.example (Postfix) with ESMTP; not a parseable date",
        ],
    ]
    return [("Received", value) for value in cases[variant % len(cases)]]


async def seed_demo_data(
    session: AsyncSession,
    settings: Settings,
    *,
    messages: int = 10_000,
) -> SeedSummary:
    """Fill the database with demo traffic. Deterministic per run count.

    A small, fully-registered subset (with stored EML files, symbols
    and transport entries) makes preview/detail views real; the rest is
    bulk-registered rows with the same shape so tables page, filter and
    chart at volume.
    """
    rng = random.Random(20261223)  # reproducible demo data

    # --- domains and users ---------------------------------------------------
    domain_ids: dict[str, int] = {}
    for name in DEMO_DOMAINS:
        existing = (
            await session.exec(select(Domain).where(Domain.name == name))
        ).first()
        if existing is None:
            existing = Domain(name=name)
            session.add(existing)
            await session.flush()
        domain_ids[name] = existing.id

    created_users = 0
    demo_email = "admin@demo.example"
    admin = (
        await session.exec(select(User).where(User.email == demo_email))
    ).first()
    if admin is None:
        session.add(
            User(
                email=demo_email,
                name="Demo Admin",
                password_hash=hash_password(DEMO_PASSWORD),
                is_admin=True,
            )
        )
        created_users += 1

    for email, name, is_domain_admin in (
        ("dadmin@demo.example", "Demo Domain Admin", True),
        ("member@demo.example", "Demo Member", False),
    ):
        user = (await session.exec(select(User).where(User.email == email))).first()
        if user is None:
            user = User(
                email=email,
                name=name,
                password_hash=hash_password(DEMO_PASSWORD),
            )
            session.add(user)
            await session.flush()
            created_users += 1
        existing_link = (
            await session.exec(
                select(UserDomain).where(UserDomain.user_id == user.id)
            )
        ).first()
        if existing_link is None:
            session.add(
                UserDomain(
                    user_id=user.id,
                    domain_id=domain_ids["demo.example"],
                    is_admin=is_domain_admin,
                )
            )

    # --- the fleet (#240) ----------------------------------------------------
    # Three nodes in the states the console must render well — a healthy
    # primary, an online agent carrying a small queue, and a disabled
    # agent that went silent — plus the dispatch trail on the agent.
    if not (await session.exec(select(Node).limit(1))).first():
        now = utcnow()
        healthy = {
            "services": {
                "postfix": {"up": True, "version": "Postfix 3.9.0"},
                "rspamd": {"up": True, "version": "Rspamd 3.10.0"},
                "redis": {"up": True, "version": "8.2.0"},
                "clamav": {"up": True, "version": "ClamAV 1.4.0"},
            },
            "queue": {
                "depth": 0,
                "oldest_age_minutes": None,
                "entries": [],
            },
            "disk_percent": 41.3,
            "load": {"1": 0.42, "5": 0.55, "15": 0.61},
        }
        agent_report = {
            "services": {
                "postfix": {"up": True, "version": "Postfix 3.9.0"},
                "rspamd": {"up": True, "version": "Rspamd 3.10.0"},
                "redis": {"up": True, "version": "8.2.0"},
                # The awkward one: virus scanning quietly gone.
                "clamav": {"up": False, "version": None},
            },
            "queue": {
                "depth": 2,
                "oldest_age_minutes": 34.0,
                "entries": [
                    {
                        "queue_id": "3F2A1B9C4D5E",
                        "queue_name": "deferred",
                        "arrival_epoch": 1766000000.5,
                        "arrival_time": "2025-12-17T09:33:20.500000Z",
                        "message_size": 2048,
                        "sender": "spammer@example.net",
                        "recipients": [
                            {
                                "address": "alice@demo.example",
                                "delay_reason": "connection refused",
                            }
                        ],
                    },
                    {
                        "queue_id": "9Z8Y7X!",
                        "queue_name": "hold",
                        "arrival_epoch": 1766000100.0,
                        "arrival_time": "2025-12-17T09:35:00Z",
                        "message_size": 128,
                        "sender": "bounce@demo.example",
                        "recipients": [],
                    },
                ],
            },
            "disk_percent": 63.7,
            "load": {"1": 1.18, "5": 0.94, "15": 0.77},
        }
        primary = Node(
            hostname="mx1.demo.example",
            kind="primary",
            version=__version__,
            address="10.0.0.1",
            last_seen_at=now,
            last_report={**healthy, "backend_version": __version__},
        )
        agent = Node(
            hostname="mx2.demo.example",
            kind="agent",
            version=__version__,
            address="10.0.0.2",
            last_seen_at=now - timedelta(seconds=17),
            last_report={**agent_report, "backend_version": __version__},
        )
        gone = Node(
            hostname="mx3.demo.example",
            kind="agent",
            version=__version__,
            address="10.0.0.3",
            enabled=False,
            offline=True,
            last_seen_at=now - timedelta(hours=3),
            last_report={**healthy, "backend_version": __version__},
        )
        session.add_all([primary, agent, gone])
        await session.flush()
        session.add_all(
            [
                NodeCommand(
                    node_id=agent.id,
                    command="queue.hold",
                    payload={"queue_id": "3F2A1B9C4D5E"},
                    status="done",
                    result="postsuper: 3F2A1B9C4D5E placed on hold",
                    created_at=now - timedelta(minutes=42),
                    claimed_at=now - timedelta(minutes=42),
                    finished_at=now - timedelta(minutes=42),
                ),
                NodeCommand(
                    node_id=agent.id,
                    command="queue.release",
                    payload={"queue_id": "9Z8Y7X!"},
                    status="error",
                    error="postsuper: 9Z8Y7X!: not in hold state",
                    created_at=now - timedelta(minutes=31),
                    claimed_at=now - timedelta(minutes=31),
                    finished_at=now - timedelta(minutes=31),
                ),
            ]
        )

    # --- allow/block entries -------------------------------------------------
    if not (await session.exec(select(ListEntry).limit(1))).first():
        session.add(
            ListEntry(
                kind="allow",
                entry_type="sender",
                value="friend@example.net",
                domain_id=None,
                note="demo: always trusted newsletter sender",
            )
        )
        session.add(
            ListEntry(
                kind="block",
                entry_type="domain",
                value="lookalike.example",
                domain_id=domain_ids["demo.example"],
                note="demo: lookalike sender domain",
            )
        )

    # --- the awkward, fully-registered subset --------------------------------
    stored = 0
    awkward = [
        # long subject
        ("deliver", _LONG_SUBJECT, "friend@example.net", ["alice@demo.example"], False),
        # empty sender
        ("deliver", "No envelope sender", None, ["alice@demo.example"], False),
        # lookalike domains
        ("add_header", "Your account was locked", "support@rnicrosoft.example", ["bob@demo.example"], False),
        ("quarantine", "Verify your PayPal account now", "paypa1-alerts@lookalike.example", ["bob@demo.example"], False),
        # unicode everywhere
        ("quarantine", _UNICODE_SUBJECT, "stranger@unknown.example", ["carol@demo.example"], False),
        # released quarantine
        ("quarantine", "Invoice you asked for", "stranger@unknown.example", ["alice@demo.example"], True),
        # learned marks
        ("deliver", "Totally not spam, promised", "stranger@unknown.example", ["alice@demo.example"], False),
        ("quarantine", "Missed ham from a partner", "colleague@corp.example", ["alice@demo.example"], False),
        # allow/block marks
        ("deliver", "The trusted newsletter", "newsletter@shop.example", ["alice@demo.example"], False),
        ("reject", "Blatant spam", "stranger@unknown.example", ["bob@demo.example"], False),
    ]

    for index, (verdict, subject, sender, recipients, released) in enumerate(awkward):
        action = {
            "deliver": "no action",
            "add_header": "add header",
            "quarantine": "quarantine",
            "reject": "reject",
        }[verdict]
        low, high = _SCORES[verdict]
        score = round(rng.uniform(low, high), 1)
        result = RspamdCheckResult(
            action=action,
            score=score,
            required_score=15.0,
            symbols={
                name: RspamdSymbol(name=name, score=value, description=description)
                for name, value, description in rng.sample(_SYMBOLS, 3)
            },
        )
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender=sender,
            recipients=recipients,
            client_ip=f"203.0.113.{index + 1}",
            client_hostname=f"host{index}.demo.example",
            headers=[
                *demo_received_headers(index),
                *([("From", sender)] if sender else []),
                ("Subject", subject),
                ("X-Mailer", "MailGuardian demo seeder"),
            ],
            raw=_demo_raw(subject, sender, f"Awkward case {index}: {subject[:60]}"),
            result=result,
            queue_id=f"DEMO{index:06X}",
        )
        stored += 1
        if verdict == "quarantine":
            if released:
                message.released_at = utcnow()
            elif index == 4:  # the unicode one gets transport noise
                session.add(
                    MessageTransportEntry(
                        message_id=message.id,
                        postfix_queue_id=message.postfix_queue_id,
                        event="deferred",
                        detail="connection to mx.demo.example timed out",
                    )
                )
        if subject.startswith("Totally not spam"):
            message.learned = "spam"
            learned_spam_message = message
        elif subject.startswith("Missed ham"):
            message.learned = "ham"
        if subject.startswith("The trusted newsletter"):
            message.allow_listed = True
        elif subject.startswith("Blatant spam"):
            message.block_listed = True
        session.add(message)
        await session.flush()

    # --- the signal-awkward cases (#238) --------------------------------------
    # History first (plain rows, no files): a calm sender with a week of
    # regular mail, and a burst sender's slow morning — 3 messages ten
    # hours ago. The burst itself lands minutes ago, below.
    now = utcnow()

    def _plain_row(
        sender: str, when: Any, subject: str, *, queue: str
    ) -> Message:
        return Message(
            domain_id=domain_ids["demo.example"],
            received_at=when,
            created_at=when,
            client_ip="198.51.100.100",
            client_hostname="relay100.demo.example",
            sender=sender,
            sender_domain=sender.rsplit("@", 1)[1],
            recipients=["alice@demo.example"],
            subject=subject,
            size=512,
            verdict="deliver",
            rspamd_verdict="deliver",
            score=-0.5,
            scanned=True,
            postfix_queue_id=queue,
        )

    plain_rows = 0
    for index in range(24):  # one mail every eight hours for eight days
        when = now - timedelta(hours=8 * 24 - index * 8)
        session.add(
            _plain_row(
                CALM_SENDER,
                when,
                f"Routine check-in {index + 1}",
                queue=f"SGN{plain_rows:08X}",
            )
        )
        plain_rows += 1
    for index in range(3):  # the burst sender's quiet morning
        when = now - timedelta(hours=10)
        session.add(
            _plain_row(
                BURST_SENDER,
                when,
                f"Delivery status notification (alert {index + 1} of 3)",
                queue=f"SGN{plain_rows:08X}",
            )
        )
        plain_rows += 1
    for index in range(8):  # eight of the nine burst messages, minutes ago
        when = now - timedelta(minutes=25)
        session.add(
            _plain_row(
                BURST_SENDER,
                when,
                f"Delivery status notification (alert {index + 1} of 9)",
                queue=f"SGN{plain_rows:08X}",
            )
        )
        plain_rows += 1

    # The five the Signal Engine will consult are registered after the
    # bulk, in production order: the milter consults at registration
    # time, before the runner has folded the message into trust.
    consultable: list[tuple[Message, dict[str, RspamdSymbol], bytes]] = []

    async def _register_case(
        sender: str,
        subject: str,
        score: float,
        symbols: dict[str, RspamdSymbol],
        body: str,
    ) -> None:
        result = RspamdCheckResult(
            action="no action", score=score, required_score=15.0, symbols=symbols
        )
        raw = _demo_raw(subject, sender, body)
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender=sender,
            recipients=["alice@demo.example"],
            client_ip="203.0.113.100",
            client_hostname="mail100.demo.example",
            headers=[
                *demo_received_headers(len(consultable)),
                ("From", sender),
                ("Subject", subject),
            ],
            raw=raw,
            result=result,
            queue_id=f"SGN{stored + len(consultable) + 1:06X}",
        )
        consultable.append((message, symbols, raw))

    async def _register_signal_cases() -> None:
        """The five, each innocent enough that Rspamd delivered it —
        the pattern is the story."""
        await _register_case(
            CALM_SENDER,
            "The usual weekly update",
            1.5,
            {
                name: RspamdSymbol(name=name, score=value, description=description)
                for name, value, description in rng.sample(_SYMBOLS, 2)
            },
            "The calm sender's latest routine mail.",
        )
        await _register_case(
            "colleague@corp.example",
            "Signed receipt for the partner shipment",
            -1.0,
            dict(AUTH_PASS_SYMBOLS),
            "Authenticated mail from a sender with history — auth-conflict stays quiet.",
        )
        await _register_case(
            NEW_SENDER,
            "Introducing myself — your new account manager",
            1.0,
            {
                name: RspamdSymbol(name=name, score=value, description=description)
                for name, value, description in rng.sample(_SYMBOLS, 2)
            },
            "A first-contact sender — nothing else suspicious.",
        )
        await _register_case(
            BURST_SENDER,
            "Delivery status notification (alert 9 of 9)",
            2.0,
            {
                name: RspamdSymbol(name=name, score=value, description=description)
                for name, value, description in rng.sample(_SYMBOLS, 2)
            },
            "The last of nine alerts in half an hour — each one innocent alone.",
        )
        await _register_case(
            AUTH_STRANGER,
            "Your account was accessed from a new device",
            3.0,
            dict(AUTH_PASS_SYMBOLS),
            "Fully authenticated, never seen here before — the flagship case.",
        )

    # --- the bulk (rows only, no files) ---------------------------------------
    # The five signal cases register afterwards, so their count is
    # reserved here to keep the requested total exact.
    for index in range(max(0, messages - stored - plain_rows - 5)):
        verdict = rng.choices(_VERDICTS, weights=(60, 15, 15, 10))[0]
        sender = rng.choice(_SENDERS) if rng.random() > 0.02 else None
        domain = rng.choice(DEMO_DOMAINS)
        recipient = f"user{rng.randint(1, 40)}@{domain}"
        low, high = _SCORES[verdict]
        received = now.replace(
            hour=rng.randint(0, 23),
            minute=rng.randint(0, 59),
            second=0,
            microsecond=0,
        )  # same day, spread over hours — keeps charts and day groups alive
        message = Message(
            domain_id=domain_ids[domain],
            received_at=received,
            created_at=received,
            client_ip=f"198.51.100.{rng.randint(1, 254)}",
            client_hostname=f"relay{rng.randint(1, 99)}.demo.example",
            sender=sender,
            sender_domain=sender.rsplit("@", 1)[1] if sender and "@" in sender else None,
            recipients=[recipient],
            subject=f"Demo message {index + 1} — routine traffic",
            size=rng.randint(200, 90_000),
            verdict=verdict,
            rspamd_verdict=verdict,
            score=round(rng.uniform(low, high), 1),
            scanned=True,
            postfix_queue_id=f"BLK{index:08X}",
        )
        # Quarantine always stores in real traffic; the seeded bulk keeps
        # that promise so preview-before-release works on every row.
        if verdict == "quarantine":
            message.stored_path = ingestion.store_raw_message(
                settings,
                str(message.uuid),
                _demo_raw(message.subject, sender, f"Bulk demo message {index + 1}"),
            )
            message.size = 256
        session.add(message)
        # a third of the bulk carries symbols so the reports views have
        # something to rank — those need the flushed id
        if index % 3 == 0:
            await session.flush()
            for name, value, description in rng.sample(_SYMBOLS, 2):
                session.add(
                    MessageScanReport(
                        message_id=message.id,
                        engine="rspamd",
                        symbol=name,
                        score=value if verdict != "deliver" else abs(value) / 2,
                        description=description,
                    )
                )
        if index % 500 == 0:
            await session.commit()

    await session.commit()

    # --- signal state, in production order (#238) -------------------------------
    # The scheduler job folds history into trust first; the five are
    # then registered and consulted exactly as the milter would —
    # before the runner has seen them, so first-contact can fire. A
    # final fold leaves the trust DB as it looks minutes later.
    signal_rows = 0
    if settings.signals_enabled:
        payload: dict[str, Any] = {"cursor": 0}
        while True:
            folded_upto = payload["cursor"]
            payload = await signals.maintain_state(
                session, payload, controller=_DemoThresholds(), settings=settings
            )
            if payload["cursor"] == folded_upto:
                break
        await signals.record_learn(
            session, message=learned_spam_message, learned="spam"
        )
        await _register_signal_cases()
        for message, symbols, raw in consultable:
            outcome = await signals.consult(
                session,
                message=message,
                symbols=symbols,
                raw=raw,
                settings=settings,
            )
            signal_rows += len(outcome.results)
        while True:
            folded_upto = payload["cursor"]
            payload = await signals.maintain_state(
                session, payload, controller=_DemoThresholds(), settings=settings
            )
            if payload["cursor"] == folded_upto:
                break
        await session.commit()
    stored += len(consultable)

    return SeedSummary(
        messages=messages,
        stored=stored,
        domains=len(domain_ids),
        users=created_users,
        signals=signal_rows,
    )
