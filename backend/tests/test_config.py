"""Settings composition tests: the SQLAlchemy URL from database components."""

import pytest

from mailguardian.config import Settings

COMPONENT_VARS = [
    "MG_DATABASE_SERVER",
    "MG_DATABASE_PORT",
    "MG_DATABASE_USER",
    "MG_DATABASE_PASSWORD",
    "MG_DATABASE_NAME",
    "MG_DATABASE_URL",
]


def fresh_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """A Settings instance unaffected by the environment or a local .env."""
    for var in COMPONENT_VARS:
        monkeypatch.delenv(var, raising=False)
    return Settings(_env_file=None)


def test_default_components_build_local_url(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = fresh_settings(monkeypatch)
    assert settings.sqlalchemy_url == (
        "postgresql+psycopg://mailguardian:mailguardian@localhost:5432/mailguardian"
    )


def test_custom_components_are_assembled(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in COMPONENT_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MG_DATABASE_SERVER", "db01.example.cloud")
    monkeypatch.setenv("MG_DATABASE_PORT", "6543")
    monkeypatch.setenv("MG_DATABASE_USER", "guard")
    monkeypatch.setenv("MG_DATABASE_PASSWORD", "s3cret")
    monkeypatch.setenv("MG_DATABASE_NAME", "mailguardian_prod")

    assert Settings(_env_file=None).sqlalchemy_url == (
        "postgresql+psycopg://guard:s3cret@db01.example.cloud:6543/mailguardian_prod"
    )


def test_special_characters_in_credentials_are_quoted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in COMPONENT_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MG_DATABASE_USER", "user@org")
    monkeypatch.setenv("MG_DATABASE_PASSWORD", "p@ss:w/rd%")

    url = Settings(_env_file=None).sqlalchemy_url
    assert url.startswith(
        "postgresql+psycopg://user%40org:p%40ss%3Aw%2Frd%25@"
    )


def test_explicit_url_overrides_components(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in COMPONENT_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MG_DATABASE_SERVER", "ignored.example.org")
    monkeypatch.setenv("MG_DATABASE_URL", "sqlite:///scratch.db")

    assert Settings(_env_file=None).sqlalchemy_url == "sqlite:///scratch.db"


def test_server_with_embedded_port_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in COMPONENT_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MG_DATABASE_SERVER", "db.example.org:6543")
    monkeypatch.setenv("MG_DATABASE_PORT", "9999")

    url = Settings(_env_file=None).sqlalchemy_url
    assert "@db.example.org:6543/" in url


def test_ipv6_server_gets_appended_port(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in COMPONENT_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MG_DATABASE_SERVER", "[2001:db8::1]")

    url = Settings(_env_file=None).sqlalchemy_url
    assert "@[2001:db8::1]:5432/" in url


def test_ipv6_server_with_port_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in COMPONENT_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MG_DATABASE_SERVER", "[2001:db8::1]:6543")

    url = Settings(_env_file=None).sqlalchemy_url
    assert "@[2001:db8::1]:6543/" in url


def test_logging_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("MG_LOG_FORMAT", "MG_LOG_LEVEL", "MG_DB_DEBUG"):
        monkeypatch.delenv(var, raising=False)

    settings = Settings(_env_file=None)
    assert settings.log_format == "console"
    assert settings.log_level == "INFO"
    assert settings.db_debug is False


def test_logging_format_is_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("MG_LOG_FORMAT", "MG_LOG_LEVEL", "MG_DB_DEBUG"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MG_LOG_FORMAT", "xml")

    with pytest.raises(ValueError):
        Settings(_env_file=None)


def test_logging_level_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("MG_LOG_FORMAT", "MG_LOG_LEVEL", "MG_DB_DEBUG"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MG_LOG_FORMAT", "json")
    monkeypatch.setenv("MG_LOG_LEVEL", "debug")
    monkeypatch.setenv("MG_DB_DEBUG", "true")

    settings = Settings(_env_file=None)
    assert settings.log_format == "json"
    assert settings.log_level == "debug"
    assert settings.db_debug is True
