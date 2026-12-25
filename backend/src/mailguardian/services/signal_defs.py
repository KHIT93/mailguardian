"""The three MVP signals (ROADMAP Phase 3, #238): first-contact,
volume burst and auth-conflict (GLOSSARY: Signal).

Importing this module registers them — the milter imports it for its
in-line consult, and the demo seed imports it so the coming panel
(#239) has real content. The contributions are deliberate: all three
firing together sum to the default ``MG_SIGNALS_MAX_WEIGHT`` (3.0) — a
message that is new, bursting and fully authenticated-but-unknown is
as suspicious as the Signal Engine is allowed to make one.

The observations are deliberately plain enough to explain in one
sentence each; the numbers behind them ride in the explanation prose.
"""

from datetime import datetime

from mailguardian.services.signals import (
    Signal,
    SignalContext,
    SignalResult,
    register_signal,
)
from mailguardian.utils import as_aware

# Quarantine-weight contributions (GLOSSARY: Quarantine Weight).
FIRST_CONTACT_WEIGHT = 0.5
VOLUME_BURST_WEIGHT = 1.0
AUTH_CONFLICT_WEIGHT = 1.5

# Burst detection: at least this many messages from the sender in the
# last hour before a burst is even considered …
BURST_MIN_MESSAGES = 5
# … and the hour must be this many times the sender's usual pace.
BURST_RATIO = 6.0
# Baseline floor: senders averaging less than a mail every four hours
# are compared as if that were their pace.
BURST_BASELINE_FLOOR = 0.25

# Rspamd's pass symbols: the R_-prefixed names are current Rspamd; the
# unprefixed ones appear in some configurations (and the demo seed).
SPF_PASS_SYMBOLS = frozenset({"R_SPF_ALLOW", "SPF_ALLOW"})
DKIM_PASS_SYMBOLS = frozenset({"R_DKIM_ALLOW", "DKIM_ALLOW"})
# DMARC_POLICY_ALLOW is the aligned pass — the one that matters here.
DMARC_PASS_SYMBOLS = frozenset({"DMARC_POLICY_ALLOW"})


def _hours_between(later: datetime, earlier: datetime) -> float:
    """Hours between two timestamps, never less than one — a sender
    first seen minutes ago is compared against a full hour."""
    return max((as_aware(later) - as_aware(earlier)).total_seconds() / 3600, 1.0)


class FirstContact(Signal):
    """The sender has never written to this receiving domain before."""

    name = "first_contact"

    def evaluate(self, context: SignalContext) -> SignalResult:
        sender = context.message.sender
        if not sender:
            return SignalResult(
                fired=False, explanation="No envelope sender to assess."
            )
        trust = context.trust
        if trust is None:
            return SignalResult(
                fired=True,
                score_contribution=FIRST_CONTACT_WEIGHT,
                explanation=(
                    f"This is the first message from {sender} to this domain "
                    "— no history to vouch for it."
                ),
            )
        notes = ""
        if trust.learned_spam or trust.learned_ham:
            notes = (
                f", marked spam {trust.learned_spam}× and ham "
                f"{trust.learned_ham}× by operators"
            )
        first = as_aware(trust.first_seen_at).strftime("%Y-%m-%d")
        return SignalResult(
            fired=False,
            explanation=(
                f"{sender} is known here since {first} with "
                f"{trust.message_count} messages{notes}."
            ),
        )


class VolumeBurst(Signal):
    """The sender's pace in the last hour is far above its usual one."""

    name = "volume_burst"

    def evaluate(self, context: SignalContext) -> SignalResult:
        recent = context.recent_count
        if recent < BURST_MIN_MESSAGES:
            return SignalResult(
                fired=False,
                explanation=(
                    f"{recent} messages from this sender in the last hour "
                    "— nothing unusual."
                ),
            )
        trust = context.trust
        if trust is None:
            return SignalResult(
                fired=True,
                score_contribution=VOLUME_BURST_WEIGHT,
                explanation=(
                    f"{recent} messages in the last hour from a sender with "
                    "no history at all."
                ),
            )
        hours = _hours_between(context.now, trust.first_seen_at)
        baseline = max(trust.message_count / hours, BURST_BASELINE_FLOOR)
        ratio = recent / baseline
        if ratio >= BURST_RATIO:
            return SignalResult(
                fired=True,
                score_contribution=VOLUME_BURST_WEIGHT,
                explanation=(
                    f"{recent} messages in the last hour — about {ratio:.0f}× "
                    "this sender's usual pace."
                ),
            )
        return SignalResult(
            fired=False,
            explanation=(
                f"{recent} in the last hour, within the usual pace "
                f"({ratio:.1f}×)."
            ),
        )


class AuthConflict(Signal):
    """Fully verified authentication from a total stranger: the
    impersonation / account-compromise shape."""

    name = "auth_conflict"
    depends_on = ("first_contact",)

    def evaluate(self, context: SignalContext) -> SignalResult:
        symbols = set(context.symbols)
        if not symbols:
            return SignalResult(
                fired=False, explanation="No scan results to assess."
            )
        passes = (
            bool(symbols & SPF_PASS_SYMBOLS),
            bool(symbols & DKIM_PASS_SYMBOLS),
            bool(symbols & DMARC_PASS_SYMBOLS),
        )
        if not all(passes):
            return SignalResult(
                fired=False,
                explanation=(
                    "Authentication did not fully pass — Rspamd's own "
                    "symbols carry that."
                ),
            )
        if not context.peers["first_contact"].fired:
            return SignalResult(
                fired=False,
                explanation="SPF, DKIM and DMARC pass, and the sender is known here.",
            )
        return SignalResult(
            fired=True,
            score_contribution=AUTH_CONFLICT_WEIGHT,
            explanation=(
                "SPF, DKIM and DMARC all verify this message, yet the sender "
                "has never written here before — the shape of a spoofed or "
                "newly compromised mailbox."
            ),
        )


register_signal(FirstContact())
register_signal(VolumeBurst())
register_signal(AuthConflict())
