"""Rspamd client tests, against an in-process mock transport."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.services.rspamd import (
    RspamdCheckResult,
    RspamdClient,
    RspamdError,
    make_rspamd_client,
)

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

CHECK_RESPONSE = {
    "action": "quarantine",
    "score": 12.4,
    "required_score": 15.0,
    "message-id": "<spam-123@example.net>",
    "digest": "abc123",
    "symbols": {
        "BAYES_SPAM": {
            "name": "Bayes spam probability",
            "score": 3.5,
            "description": "Message marked as spam via Bayes",
            "options": ["1.00"],
        },
        "RBL_SPAMHAUS": {
            "name": "Spamhaus RBL",
            "score": 2.0,
            "options": ["203.0.113.7"],
        },
    },
}


def mock_client(handler: Callable[[httpx.Request], httpx.Response]) -> RspamdClient:
    return make_rspamd_client(
        base_url="http://rspamd.test",
        password="secret",
        transport=httpx.MockTransport(handler),
    )


def test_check_v2_parses_response() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(
            {
                "From": request.headers["From"],
                "Rcpt": request.headers["Rcpt"],
                "IP": request.headers["IP"],
                "Queue-Id": request.headers["Queue-Id"],
                "Password": request.headers["Password"],
            }
        )
        return httpx.Response(200, json=CHECK_RESPONSE)

    client = mock_client(handler)

    async def run() -> RspamdCheckResult:
        try:
            return await client.check_v2(
                b"raw message bytes",
                sender="sender@example.net",
                recipients=["rcpt@example.org"],
                client_ip="203.0.113.7",
                helo="mail.example.net",
                queue_id="3F2A1B9C4D5E",
            )
        finally:
            await client.aclose()


    result = asyncio.run(run())

    assert seen["From"] == "sender@example.net"
    assert seen["Rcpt"] == "rcpt@example.org"
    assert seen["IP"] == "203.0.113.7"
    assert seen["Queue-Id"] == "3F2A1B9C4D5E"
    assert seen["Password"] == "secret"

    assert result.action == "quarantine"
    assert result.verdict == "quarantine"
    assert result.transient is False
    assert result.score == pytest.approx(12.4)
    assert result.symbols["BAYES_SPAM"].score == pytest.approx(3.5)
    assert result.rbl_symbols.keys() == {"RBL_SPAMHAUS"}


@pytest.mark.parametrize(
    ("action", "expected_verdict", "transient"),
    [
        ("no action", "deliver", False),
        ("add header", "add_header", False),
        ("rewrite subject", "add_header", False),
        ("quarantine", "quarantine", False),
        ("reject", "reject", False),
        ("soft reject", None, True),
        ("greylist", None, True),
    ],
)
def test_verdict_mapping(action: str, expected_verdict: str | None, transient: bool) -> None:
    result = RspamdCheckResult(action=action)
    assert result.verdict == expected_verdict
    assert result.transient is transient


def test_check_v2_raises_on_server_error() -> None:
    client = mock_client(lambda request: httpx.Response(503, json={"error": "down"}))

    async def run() -> None:
        try:
            await client.check_v2(b"x", sender="a@b.c", recipients=["d@e.f"])
        except RspamdError as exc:
            assert "503" in str(exc)
        else:
            raise AssertionError("expected RspamdError")


    asyncio.run(run())


def test_check_v2_raises_when_unreachable() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host")

    client = mock_client(handler)

    async def run() -> None:
        try:
            await client.check_v2(b"x", sender="a@b.c", recipients=["d@e.f"])
        except RspamdError:
            pass
        else:
            raise AssertionError("expected RspamdError")


    asyncio.run(run())


def test_learn_endpoints() -> None:
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if "learnspam" in request.url.path:
            return httpx.Response(200, json={"success": True})
        return httpx.Response(406, json={"success": False})


    client = mock_client(handler)

    async def run() -> tuple[bool, bool]:
        try:
            spam = await client.learn_spam(b"raw", sender="a@b.c", recipients=["d@e.f"])
            ham = await client.learn_ham(b"raw", sender="a@b.c", recipients=["d@e.f"])
            return spam, ham
        finally:
            await client.aclose()

    spam, ham = asyncio.run(run())
    assert spam is True  # 200
    assert ham is False  # 406: already learned
    assert seen_paths == ["/learnspam", "/learnham"]
