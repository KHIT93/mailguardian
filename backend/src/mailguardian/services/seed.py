"""Demo data seeding for console work (GLOSSARY: Message, Verdict).

The awkward cases are the point (#253): messages with long subjects,
empty senders, lookalike domains, unicode, unscanned mail, released
quarantine, learned marks, transport entries and stored EML files — so
UI work does not wait for the milter (#222). Development tooling only;
never run against a production database.
"""

import random
from dataclasses import dataclass

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import (
    Domain,
    ListEntry,
    Message,
    MessageScanReport,
    MessageTransportEntry,
    User,
    UserDomain,
)
from mailguardian.security import hash_password
from mailguardian.services import ingestion
from mailguardian.services.rspamd import RspamdCheckResult, RspamdSymbol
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
        elif subject.startswith("Missed ham"):
            message.learned = "ham"
        if subject.startswith("The trusted newsletter"):
            message.allow_listed = True
        elif subject.startswith("Blatant spam"):
            message.block_listed = True
        session.add(message)
        await session.flush()

    # --- the bulk (rows only, no files) ---------------------------------------
    now = utcnow()
    for index in range(max(0, messages - stored)):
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
    return SeedSummary(
        messages=messages,
        stored=stored,
        domains=len(domain_ids),
        users=created_users,
    )
