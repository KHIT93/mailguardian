"""Notification catalogue tests (#261).

The catalogue is policy as code: every class is marked always-on,
toggleable or manual, toggleable classes carry one settings flag whose
default matches the catalogue, and the defaults keep a fresh install
silent — nothing sends until a class *and* a transport with a
recipient are configured.
"""

from typing import Any

from pydantic.fields import FieldInfo

from mailguardian.config import Settings
from mailguardian.services.notification_defs import (
    CATALOGUE,
    CATALOGUE_BY_KEY,
    NotificationClass,
    class_enabled,
    setting_name,
)

EXPECTED_KEYS = {
    "security.account_change",
    "security.signin_alert",
    "system.alert",
    "node.offline",
    "quarantine.digest",
    "test.message",
}


def make_settings(**overrides: Any) -> Settings:
    """Settings isolated from the environment, with catalogue defaults."""
    values: dict[str, Any] = {
        "notify_system_alerts_enabled": True,
        "notify_node_offline_enabled": True,
        "notify_digest_enabled": False,
        "notify_admin_recipients": [],
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_the_catalogue_is_the_agreed_one() -> None:
    assert {notification_class.key for notification_class in CATALOGUE} == EXPECTED_KEYS
    # The lookup covers every entry exactly once.
    assert set(CATALOGUE_BY_KEY) == EXPECTED_KEYS
    assert all(isinstance(cls, NotificationClass) for cls in CATALOGUE_BY_KEY.values())


def test_toggleable_classes_carry_a_flag_matching_their_default() -> None:
    fields: dict[str, FieldInfo] = Settings.model_fields
    for notification_class in CATALOGUE:
        if notification_class.policy != "toggleable":
            continue
        assert notification_class.setting_attr is not None
        # The advertised default is the real Settings default — no drift
        # between the catalogue and the configuration surface.
        assert fields[notification_class.setting_attr].default == (
            notification_class.default_enabled
        )
        assert setting_name(notification_class) == (
            f"MG_{notification_class.setting_attr.upper()}"
        )


def test_security_notices_have_no_switch() -> None:
    for key in ("security.account_change", "security.signin_alert"):
        notification_class = CATALOGUE_BY_KEY[key]
        assert notification_class.policy == "always-on"
        assert notification_class.setting_attr is None
        assert setting_name(notification_class) is None
        # No flag exists to silence them — flipping every toggle there
        # is leaves them permitted.
        settings = make_settings(
            notify_system_alerts_enabled=False,
            notify_node_offline_enabled=False,
            notify_digest_enabled=False,
        )
        assert class_enabled(notification_class, settings) is True


def test_toggleable_classes_follow_their_flag() -> None:
    digest = CATALOGUE_BY_KEY["quarantine.digest"]
    system_alert = CATALOGUE_BY_KEY["system.alert"]
    node_offline = CATALOGUE_BY_KEY["node.offline"]

    assert class_enabled(digest, make_settings()) is False
    assert class_enabled(digest, make_settings(notify_digest_enabled=True)) is True
    assert class_enabled(system_alert, make_settings()) is True
    assert class_enabled(
        system_alert, make_settings(notify_system_alerts_enabled=False)
    ) is False
    assert class_enabled(node_offline, make_settings()) is True
    assert class_enabled(
        node_offline, make_settings(notify_node_offline_enabled=False)
    ) is False


def test_defaults_keep_a_fresh_install_silent() -> None:
    settings = Settings(_env_file=None)
    # The opt-in class stays off, no recipients are pinned, and the
    # transport layer has no sender identity — both gates shut.
    assert settings.notify_digest_enabled is False
    assert settings.notify_admin_recipients == []
    assert settings.notify_from == ""


def test_what_is_implemented_today() -> None:
    for notification_class in CATALOGUE:
        if notification_class.key in (
            "test.message",
            "security.account_change",
            "security.signin_alert",
            "system.alert",
            "quarantine.digest",
        ):
            assert notification_class.implemented is True
        else:
            # Only node.offline remains, waiting on #240; until then a
            # toggle exists but nothing sends.
            assert notification_class.implemented is False
    # The manual class stays manual.
    assert CATALOGUE_BY_KEY["test.message"].policy == "manual"
