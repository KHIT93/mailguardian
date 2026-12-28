"""Outbound notification transport tests (#262).

Every transport is exercised against a fake: a shell script for the
local sendmail handoff, a stubbed :mod:`smtplib` for SMTP, an injected
``sendgrid`` module for the optional SDK path, and a fake
:class:`httpx.AsyncClient` for the webhook. No test talks to a real
mail server, provider or endpoint.
"""

import asyncio
import hashlib
import hmac
import importlib.util
import json
import smtplib
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from mailguardian.config import Settings
from mailguardian.services import outbound
from mailguardian.services.outbound import (
    LocalTransport,
    OutboundError,
    OutboundMessage,
    SendGridTransport,
    SmtpTransport,
    WebhookTransport,
    build_mime,
    build_test_message,
)


def make_settings(**overrides: Any) -> Settings:
    """Settings isolated from the environment, with notify overrides."""
    values: dict[str, Any] = {
        "notify_from": "MailGuardian <mailguardian@example.org>",
        "notify_reply_to": None,
        "notify_timeout_seconds": 5.0,
        "notify_smtp_host": None,
        "notify_smtp_port": 587,
        "notify_smtp_security": "starttls",
        "notify_smtp_username": None,
        "notify_smtp_password": None,
        "notify_sendgrid_api_key": None,
        "notify_webhook_url": None,
        "notify_webhook_secret": None,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def make_message(**overrides: Any) -> OutboundMessage:
    values: dict[str, Any] = {
        "subject": "Test notification",
        "text": "Hello from MailGuardian",
        "recipients": ["recipient@example.org"],
        "html": "<p>Hello from MailGuardian</p>",
    }
    values.update(overrides)
    return OutboundMessage(**values)


def write_sendmail(tmp_path: Path, *, fail: bool = False) -> Path:
    """A no-op (or always-failing) sendmail stand-in."""
    script = tmp_path / ("fail-sendmail" if fail else "fake-sendmail")
    if fail:
        script.write_text(
            "#!/bin/sh\ncat > /dev/null\necho 'relaying denied' >&2\nexit 1\n",
            encoding="utf-8",
        )
    else:
        script.write_text(
            "#!/bin/sh\ncat > /dev/null\nexit 0\n", encoding="utf-8"
        )
    script.chmod(0o755)
    return script


# --- MIME rendering ------------------------------------------------------


def test_build_mime_requires_sender_and_recipients() -> None:
    settings = make_settings(notify_from="")
    with pytest.raises(OutboundError, match="MG_NOTIFY_FROM"):
        build_mime(settings, make_message())

    settings = make_settings()
    with pytest.raises(OutboundError, match="No recipients"):
        build_mime(settings, make_message(recipients=[]))


def test_build_mime_sets_identity_and_auto_reply_headers() -> None:
    settings = make_settings()
    mail = build_mime(settings, make_message())

    assert mail["From"] == "MailGuardian <mailguardian@example.org>"
    assert mail["To"] == "recipient@example.org"
    assert mail["Subject"] == "Test notification"
    assert mail["Reply-To"] is None
    assert mail["Auto-Submitted"] == "auto-generated"
    assert mail["X-Auto-Response-Suppress"] == "all"
    assert mail["Date"] is not None
    assert mail["Message-ID"] is not None

    settings = make_settings(notify_reply_to="postmaster@example.org")
    mail = build_mime(settings, make_message())
    assert mail["Reply-To"] == "postmaster@example.org"


def test_build_mime_carries_text_and_html_bodies() -> None:
    settings = make_settings()
    mail = build_mime(settings, make_message())
    raw = mail.as_string()
    assert "Hello from MailGuardian" in raw
    assert '<p>Hello from MailGuardian</p>' in raw


# --- Local transport -----------------------------------------------------


def test_local_transport_hands_off_to_sendmail(tmp_path: Path) -> None:
    settings = make_settings(sendmail_path=str(write_sendmail(tmp_path)))
    transport = LocalTransport()

    available, reason = transport.availability(settings)
    assert (available, reason) == (True, None)

    asyncio.run(transport.send(settings, make_message()))


def test_local_transport_reports_sendmail_failure(tmp_path: Path) -> None:
    settings = make_settings(sendmail_path=str(write_sendmail(tmp_path, fail=True)))
    transport = LocalTransport()

    with pytest.raises(OutboundError, match="relaying denied"):
        asyncio.run(transport.send(settings, make_message()))


# --- SMTP transport ------------------------------------------------------


class FakeSMTP:
    """Records what the SMTP transport asks smtplib to do."""

    last: "FakeSMTP | None" = None

    def __init__(self, host: str, port: int, timeout: float = 5.0) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.started_tls = False
        self.logged_in: tuple[str, str] | None = None
        self.sent: dict[str, Any] | None = None
        FakeSMTP.last = self

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def starttls(self) -> None:
        self.started_tls = True

    def login(self, username: str, password: str) -> None:
        self.logged_in = (username, password)

    def send_message(self, msg: Any, *, from_addr: str, to_addrs: list[str]) -> None:
        self.sent = {"from": from_addr, "to": to_addrs, "msg": msg}


def test_smtp_transport_uses_starttls_login_and_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    settings = make_settings(
        notify_smtp_host="smtp.example.org",
        notify_smtp_security="starttls",
        notify_smtp_username="mailguardian",
        notify_smtp_password="secret",
    )
    transport = SmtpTransport()

    available, reason = transport.availability(settings)
    assert (available, reason) == (True, None)

    asyncio.run(transport.send(settings, make_message()))

    assert FakeSMTP.last is not None
    assert FakeSMTP.last.host == "smtp.example.org"
    assert FakeSMTP.last.port == 587
    assert FakeSMTP.last.started_tls is True
    assert FakeSMTP.last.logged_in == ("mailguardian", "secret")
    assert FakeSMTP.last.sent is not None
    assert FakeSMTP.last.sent["from"] == "mailguardian@example.org"
    assert FakeSMTP.last.sent["to"] == ["recipient@example.org"]


def test_smtp_transport_requires_a_host() -> None:
    settings = make_settings()
    transport = SmtpTransport()
    available, reason = transport.availability(settings)
    assert available is False
    assert reason == "MG_NOTIFY_SMTP_HOST is not set"


# --- SendGrid transport --------------------------------------------------


class FakeSendGridClient:
    last: "FakeSendGridClient | None" = None

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        FakeSendGridClient.last = self

    def send(self, mail: Any) -> Any:
        self.mail = mail
        return types.SimpleNamespace(status_code=202, body=b"")


def install_fake_sendgrid(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make `import sendgrid` and `importlib.util.find_spec` succeed."""
    helpers = types.ModuleType("sendgrid.helpers.mail")

    class FakeMail:
        def __init__(self, **kwargs: Any) -> None:
            self.__dict__.update(kwargs)
            self.reply_to = None

    class FakeReplyTo:
        def __init__(self, address: str) -> None:
            self.address = address

    helpers.Mail = FakeMail
    helpers.ReplyTo = FakeReplyTo

    helpers_pkg = types.ModuleType("sendgrid.helpers")
    helpers_pkg.mail = helpers

    sendgrid = types.ModuleType("sendgrid")
    sendgrid.SendGridAPIClient = FakeSendGridClient
    sendgrid.helpers = helpers_pkg

    monkeypatch.setitem(sys.modules, "sendgrid", sendgrid)
    monkeypatch.setitem(sys.modules, "sendgrid.helpers", helpers_pkg)
    monkeypatch.setitem(sys.modules, "sendgrid.helpers.mail", helpers)

    original_find_spec = importlib.util.find_spec

    def fake_find_spec(name: str, package: str | None = None) -> Any:
        if name == "sendgrid":
            return types.SimpleNamespace()
        return original_find_spec(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)


def test_sendgrid_availability_needs_key_and_sdk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = SendGridTransport()

    settings = make_settings(notify_sendgrid_api_key=None)
    available, reason = transport.availability(settings)
    assert available is False
    assert reason == "MG_NOTIFY_SENDGRID_API_KEY is not set"

    # Key set, but the SDK is not importable.
    real_find_spec = importlib.util.find_spec

    def missing(name: str, package: str | None = None) -> Any:
        return None if name == "sendgrid" else real_find_spec(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", missing)
    settings = make_settings(notify_sendgrid_api_key="SG.test-key")
    available, reason = transport.availability(settings)
    assert available is False
    assert "uv sync --extra sendgrid" in reason

    # Key set and the SDK is importable.
    install_fake_sendgrid(monkeypatch)
    available, reason = transport.availability(settings)
    assert (available, reason) == (True, None)


def test_sendgrid_transport_delivers_through_the_sdk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_sendgrid(monkeypatch)
    settings = make_settings(
        notify_sendgrid_api_key="SG.test-key",
        notify_reply_to="postmaster@example.org",
    )
    transport = SendGridTransport()

    asyncio.run(transport.send(settings, make_message()))

    assert FakeSendGridClient.last is not None
    assert FakeSendGridClient.last.api_key == "SG.test-key"
    mail = FakeSendGridClient.last.mail
    assert mail.from_email == "mailguardian@example.org"
    assert mail.to_emails == ["recipient@example.org"]
    assert mail.subject == "Test notification"
    assert mail.plain_text_content == "Hello from MailGuardian"
    assert mail.html_content == "<p>Hello from MailGuardian</p>"
    assert mail.reply_to is not None
    assert mail.reply_to.address == "postmaster@example.org"


# --- Webhook transport ---------------------------------------------------


class FakeWebhookResponse:
    def __init__(self, status_code: int, text: str) -> None:
        self.status_code = status_code
        self.text = text


class FakeAsyncClient:
    last: "FakeAsyncClient | None" = None

    def __init__(self, timeout: float | None = None) -> None:
        self.timeout = timeout
        self.posts: list[dict[str, Any]] = []
        FakeAsyncClient.last = self

    async def __aenter__(self) -> "FakeAsyncClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def post(
        self, url: str, *, content: bytes, headers: dict[str, str]
    ) -> FakeWebhookResponse:
        self.posts.append(
            {"url": url, "content": content, "headers": dict(headers)}
        )
        return FakeWebhookResponse(204, "")


def test_webhook_transport_signs_and_posts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(outbound.httpx, "AsyncClient", FakeAsyncClient)
    settings = make_settings(
        notify_webhook_url="https://alerts.example.org/hooks/mailguardian",
        notify_webhook_secret="shared-secret",
    )
    transport = WebhookTransport()

    available, reason = transport.availability(settings)
    assert (available, reason) == (True, None)

    asyncio.run(transport.send(settings, make_message()))

    assert FakeAsyncClient.last is not None
    assert FakeAsyncClient.last.timeout == 5.0
    post = FakeAsyncClient.last.posts[0]
    assert post["url"] == "https://alerts.example.org/hooks/mailguardian"
    payload = json.loads(post["content"])
    assert payload["subject"] == "Test notification"
    assert payload["to"] == ["recipient@example.org"]
    expected = hmac.new(
        b"shared-secret", post["content"], hashlib.sha256
    ).hexdigest()
    assert post["headers"]["X-MailGuardian-Signature"] == f"sha256={expected}"


def test_webhook_transport_requires_a_url() -> None:
    settings = make_settings()
    transport = WebhookTransport()
    available, reason = transport.availability(settings)
    assert available is False
    assert reason == "MG_NOTIFY_WEBHOOK_URL is not set"


# --- Registry and dispatch -----------------------------------------------


def test_available_transports_reports_every_transport() -> None:
    settings = make_settings()
    infos = outbound.available_transports(settings)
    by_name = {info.name: info for info in infos}
    assert set(by_name) == {"local", "smtp", "sendgrid", "webhook"}
    assert by_name["local"].available is True
    assert by_name["smtp"].available is False
    assert by_name["sendgrid"].available is False
    assert by_name["webhook"].available is False


def test_send_notification_refuses_an_unavailable_transport() -> None:
    settings = make_settings(notify_transport="smtp")
    with pytest.raises(OutboundError, match="MG_NOTIFY_SMTP_HOST"):
        asyncio.run(outbound.send_notification(settings, make_message()))


def test_build_test_message_uses_overrides() -> None:
    message = build_test_message(
        "alice@example.org", subject="Ping", text="Are you there?"
    )
    assert message.subject == "Ping"
    assert message.text == "Are you there?"
    assert message.recipients == ["alice@example.org"]
    assert message.html is not None
