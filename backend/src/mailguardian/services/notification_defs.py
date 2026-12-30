"""The notification catalogue and opt-in policy (#261).

MailGuardian sends six classes of its own mail. This module is the
single source of truth for *what* they are and *whether* one may send:
the docs table (``docs/notifications.md``), the API/CLI surfaces and
the producers (#265–#269) all cite these keys.

The policy has three shapes:

- ``always-on`` — security notices. There is deliberately no switch: a
  user whose password changed must hear about it. They still send only
  once a transport and a recipient are configured.
- ``toggleable`` — monitoring mail. One settings flag each, defaulting
  per the catalogue; the digest is the opt-in class, off by default.
- ``manual`` — the test message: no automatic sends, always available
  on demand.

Nothing here decides *how* mail is delivered — that is the transport
layer (#262, ``services/outbound.py``) — and no class sends anything
until both the class and a delivery transport with a recipient are
configured. A fresh install is silent. The safety rules every producer
must follow (links never act, no tokenized links, hostile sender and
subject text) are documented alongside the catalogue table.
"""

from dataclasses import dataclass
from typing import Literal

from mailguardian.config import Settings

NotificationPolicy = Literal["always-on", "toggleable", "manual"]


@dataclass(frozen=True)
class NotificationClass:
    """One catalogue entry: what it is, who receives it, and its policy.

    ``setting_attr`` names the :class:`Settings` flag behind a
    toggleable class; it is ``None`` for always-on and manual classes,
    which have no switch on purpose. ``implemented`` marks whether the
    producer exists yet — the catalogue is agreed up front, the senders
    land issue by issue.
    """

    key: str
    title: str
    description: str
    recipient: str
    policy: NotificationPolicy
    setting_attr: str | None = None
    default_enabled: bool = True
    implemented: bool = False


CATALOGUE: tuple[NotificationClass, ...] = (
    NotificationClass(
        key="security.account_change",
        title="Security settings changed",
        description=(
            "A password, TOTP authenticator, passkey or recovery-code "
            "change on the account, sent immediately."
        ),
        recipient="The affected user",
        policy="always-on",
        # Live (#265): the account-security endpoints record request
        # context and queue the notice through the outbox (#264).
        implemented=True,
    ),
    NotificationClass(
        key="security.signin_alert",
        title="Lockout or suspicious sign-in",
        description=(
            "A lockout or a sign-in from somewhere new, sent immediately "
            "and capped per hour so flapping cannot flood anyone."
        ),
        recipient="The user; global admins too for admin accounts",
        policy="always-on",
        # Live (#266): sign-in detection against a per-user baseline,
        # plus lockout notices to the admin channel.
        implemented=True,
    ),
    NotificationClass(
        key="system.alert",
        title="Mail flow or filtering at risk",
        description=(
            "A service, queue, disk or database problem affecting mail: "
            "one alert when it starts, reminders, one notice on recovery."
        ),
        recipient="Global admins",
        policy="toggleable",
        setting_attr="notify_system_alerts_enabled",
        # Live (#267): the alert state engine — confirmation damping,
        # one-thread notifications, ack/snooze, impact wording.
        implemented=True,
    ),
    NotificationClass(
        key="node.offline",
        title="Node offline",
        description=(
            "A fleet node going silent after a ~5-minute grace period, "
            "and its recovery."
        ),
        recipient="Global admins",
        policy="toggleable",
        setting_attr="notify_node_offline_enabled",
        # Live (#240): the fleet.checks job watches node heartbeat
        # stamps — offline past the grace, one notice each way.
        implemented=True,
    ),
    NotificationClass(
        key="quarantine.digest",
        title="Quarantine digest",
        description=(
            "Held mail for one user, daily or weekly, sent only when "
            "something new was held."
        ),
        recipient="End users",
        policy="toggleable",
        setting_attr="notify_digest_enabled",
        default_enabled=False,
        # Live (#269): the per-user digest — frequency, metadata level,
        # no empty sends, retention countdown.
        implemented=True,
    ),
    NotificationClass(
        key="test.message",
        title="Test message",
        description="One manual send to prove the delivery transport works.",
        recipient="An address an admin enters",
        policy="manual",
        implemented=True,  # `mgctl notify test` / POST /notifications/test (#262)
    ),
)

CATALOGUE_BY_KEY: dict[str, NotificationClass] = {
    notification_class.key: notification_class for notification_class in CATALOGUE
}


def setting_name(notification_class: NotificationClass) -> str | None:
    """The ``MG_*`` environment variable behind a toggleable class."""
    if notification_class.setting_attr is None:
        return None
    return f"MG_{notification_class.setting_attr.upper()}"


def class_enabled(notification_class: NotificationClass, settings: Settings) -> bool:
    """The opt-in policy: may this class send right now?

    Always-on and manual classes are always permitted; a toggleable
    class follows its settings flag. This is policy only — sending also
    needs a configured transport (#262), and every producer applies its
    own caps and dedupe rules on top.
    """
    if notification_class.setting_attr is None:
        return True
    return bool(getattr(settings, notification_class.setting_attr))
