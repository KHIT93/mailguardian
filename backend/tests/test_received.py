"""Received-chain parsing, persistence and relay-path API tests (#260)."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import Message, MessageReceivedHop
from mailguardian.parsers.received import (
    is_public_ip,
    parse_received_chain,
    parse_received_header,
)
from mailguardian.runtime import CoreContainer
from mailguardian.services import ingestion
from mailguardian.services.geoip import GeoIPService
from tests.test_auth import auth_headers, bootstrap
from tests.test_geoip import _enable, _record

API = "/api/v1/messages"
SessionFn = Callable[[AsyncSession], Awaitable[Any]]

GB_IP = "81.2.69.160"
US_IP = "8.8.8.8"
V6_IP = "2001:4860:4860::8888"


# --- parser ----------------------------------------------------------------


def test_parse_standard_received_header() -> None:
    hop = parse_received_header(
        "from mail.example.com (mail.example.com [81.2.69.160])\r\n"
        "\tby mx.example.org (Postfix) with ESMTPS id 3F2A1B9C4D5E\r\n"
        "\tfor <victim@example.org>; Sat, 26 Dec 2026 10:00:00 +0100 (CET)"
    )
    assert hop.from_host == "mail.example.com"
    assert hop.rdns == "mail.example.com"
    assert hop.ip == "81.2.69.160"
    assert hop.is_public is True
    assert hop.by_host == "mx.example.org"
    assert hop.timestamp == datetime(2026, 12, 26, 9, 0, tzinfo=UTC)


def test_parse_ipv6_literals_and_mapped_addresses() -> None:
    prefixed = parse_received_header(
        "from edge.example ([IPv6:2001:4860:4860::8888]) "
        "by mx.example.org (Postfix) with ESMTPS; "
        "26 Dec 2026 10:00:00 +0000"
    )
    assert prefixed.ip == V6_IP
    assert prefixed.is_public is True
    assert prefixed.rdns is None  # no hostname in the comment

    bare = parse_received_header(
        "from host.example (2a00:1450:4013:c01::1a) by mx.example; "
        "Sat, 26 Dec 2026 10:00:00 +0000"
    )
    assert bare.ip == "2a00:1450:4013:c01::1a"
    assert bare.is_public is True

    mapped = parse_received_header(
        "from foo.example ([::ffff:81.2.69.160]) by bar.example; "
        "Sat, 26 Dec 2026 10:00:00 -0000"
    )
    assert mapped.ip == "81.2.69.160"  # normalized to its IPv4 form
    assert mapped.timestamp == datetime(2026, 12, 26, 10, 0, tzinfo=UTC)


def test_parse_comments_forward_chain_and_missing_rdns() -> None:
    qmail = parse_received_header(
        "from unknown (HELO mail.sender.example) "
        "(unknown [89.160.20.112]) (forwarded via [10.0.0.7]) "
        "by mx.example.org with ESMTP id ABC; Sat, 26 Dec 2026 10:00:00 +0000"
    )
    assert qmail.from_host == "unknown"
    assert qmail.ip == "89.160.20.112"  # first IP in the comment chain
    assert qmail.is_public is True
    assert qmail.by_host == "mx.example.org"
    assert qmail.rdns is None  # "unknown" is not a real rDNS name

    no_rdns = parse_received_header(
        "from [216.160.83.56] by mx.example.org (Postfix) with ESMTP; "
        "Sat, 26 Dec 2026 10:00:00 +0000"
    )
    assert no_rdns.from_host is None
    assert no_rdns.rdns is None
    assert no_rdns.ip == "216.160.83.56"
    assert no_rdns.is_public is True


def test_parse_malformed_entries_and_lying_helo() -> None:
    garbage = parse_received_header("this is not a valid Received header")
    assert garbage.from_host is None
    assert garbage.by_host is None
    assert garbage.ip is None
    assert garbage.timestamp is None

    empty = parse_received_header("")
    assert empty.ip is None

    qmail_env = parse_received_header(
        "Received: (qmail 12345 invoked from network); "
        "26 Dec 2026 10:00:00 -0000"
    )
    assert qmail_env.ip is None
    assert qmail_env.timestamp == datetime(2026, 12, 26, 10, 0, tzinfo=UTC)

    lying = parse_received_header(
        "from trusted-bank.example (unknown [175.16.199.177]) "
        "by mx.example.org with ESMTPS; not a date"
    )
    assert lying.from_host == "trusted-bank.example"  # claimed, unverified
    assert lying.ip == "175.16.199.177"
    assert lying.timestamp is None


def test_public_vs_internal_classification() -> None:
    for ip in (
        "81.2.69.160",
        "8.8.8.8",
        V6_IP,
    ):
        assert is_public_ip(ip) is True, ip
    for ip in (
        None,
        "",
        "not-an-ip",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "127.0.0.1",
        "169.254.1.1",
        "100.64.0.1",
        "203.0.113.5",
        "198.51.100.10",
        "224.0.0.1",
        "2001:db8::1",
        "fe80::1",
        "fc00::1",
        "::1",
    ):
        assert is_public_ip(ip) is False, ip


def test_parse_received_chain_is_origin_first() -> None:
    newest_first = [
        "from relay.example (relay.example [8.8.8.8]) by mx.example.org; "
        "Sat, 26 Dec 2026 10:02:00 +0000",
        "from origin.example (origin.example [81.2.69.160]) by relay.example; "
        "Sat, 26 Dec 2026 10:01:00 +0000",
        "malformed line",
    ]
    hops = parse_received_chain(newest_first)
    assert [hop.ip for hop in hops] == [None, GB_IP, US_IP]
    assert [hop.by_host for hop in hops] == [None, "relay.example", "mx.example.org"]


# --- persistence and API ---------------------------------------------------


def test_register_message_persists_and_deletes_hops(
    tmp_path: Path, run_db: Callable[[SessionFn], Any]
) -> None:
    settings = Settings(_env_file=None, message_store_dir=str(tmp_path / "store"))
    headers = [
        (
            "Received",
            "from relay.example (relay.example [8.8.8.8]) by mx.example.org; "
            "Sat, 26 Dec 2026 10:02:00 +0000",
        ),
        (
            "Received",
            "from origin.example (origin.example [81.2.69.160]) by relay.example; "
            "Sat, 26 Dec 2026 10:01:00 +0000",
        ),
        ("Received", "malformed hop"),
        ("From", "sender@example.net"),
        ("Subject", "Relay test"),
    ]

    async def register(session: AsyncSession) -> list[tuple[Any, ...]]:
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender="sender@example.net",
            recipients=["victim@example.org"],
            client_ip=US_IP,
            client_hostname="relay.example",
            headers=headers,
            raw=b"Subject: Relay test\r\n\r\nhello\r\n",
            result=None,
            queue_id="ABC123",
        )
        rows = (
            await session.exec(
                select(MessageReceivedHop)
                .where(MessageReceivedHop.message_id == message.id)
                .order_by(MessageReceivedHop.position)
            )
        ).all()
        return [
            (row.position, row.from_host, row.ip, row.is_public, row.timestamp)
            for row in rows
        ]

    rows = run_db(register)
    assert [row[0] for row in rows] == [0, 1, 2]  # origin-first positions
    assert rows[0][1:] == (None, None, False, None)  # malformed hop kept
    assert rows[1][1] == "origin.example"
    assert rows[1][2] == GB_IP
    assert rows[1][3] is True
    assert rows[2][1] == "relay.example"
    assert rows[2][2] == US_IP

    async def delete(session: AsyncSession) -> int:
        message = (await session.exec(select(Message))).one()
        assert message is not None
        await ingestion.delete_stored_message(session, settings, message)
        await session.commit()
        return len((await session.exec(select(MessageReceivedHop))).all())

    assert run_db(delete) == 0


def _register_relay_message(
    run_db: Callable[[SessionFn], Any], tmp_path: Path
) -> str:
    settings = Settings(_env_file=None, message_store_dir=str(tmp_path / "store"))
    newest_first = [
        (
            "Received",
            "from forwarder.example (forwarder.example [8.8.8.8]) "
            "by mx.example.org (Postfix) with ESMTPS id TOP; "
            "Sat, 26 Dec 2026 10:03:00 +0000",
        ),
        (
            "Received",
            "from relay.internal (relay.internal [10.0.0.5]) "
            "by forwarder.example with ESMTP id MID; "
            "Sat, 26 Dec 2026 10:02:00 +0000",
        ),
        (
            "Received",
            "from origin.example (origin.example [81.2.69.160]) "
            "by relay.internal with ESMTP id LOW; "
            "Sat, 26 Dec 2026 10:01:00 +0000",
        ),
        ("Received", "total garbage"),
    ]

    async def seed(session: AsyncSession) -> str:
        message = await ingestion.register_message(
            session,
            settings=settings,
            sender="sender@example.net",
            recipients=["victim@example.org"],
            client_ip=US_IP,
            client_hostname="forwarder.example",
            headers=[
                *newest_first,
                ("From", "sender@example.net"),
                ("Subject", "Relay path"),
            ],
            raw=b"Subject: Relay path\r\n\r\nhello\r\n",
            result=None,
            queue_id="RELAY1",
        )
        return str(message.uuid)

    return run_db(seed)


def test_detail_relay_path_without_and_with_geoip(
    client: TestClient,
    run_db: Callable[[SessionFn], Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = bootstrap(client)["token"]
    headers = auth_headers(token)
    message_uuid = _register_relay_message(run_db, tmp_path)

    # GeoIP off: the full path is still there, countries are just quiet.
    detail = client.get(f"{API}/{message_uuid}", headers=headers).json()
    hops = detail["relay_path"]
    assert [hop["position"] for hop in hops] == [0, 1, 2, 3]
    assert [hop["ip"] for hop in hops] == [None, GB_IP, "10.0.0.5", US_IP]
    assert [hop["is_public"] for hop in hops] == [False, True, False, True]
    assert all(hop["country"] is None for hop in hops)
    assert detail["originating_ip"] == GB_IP
    # Originating is the first public hop in origin-first order, not the
    # newest public hop and never an internal hop.
    assert [hop["is_originating"] for hop in hops] == [False, True, False, False]
    assert hops[1]["from_host"] == "origin.example"
    assert hops[1]["by_host"] == "relay.internal"
    assert hops[1]["timestamp"].startswith("2026-12-26T10:01:00")
    assert hops[0]["from_host"] is None  # malformed hop still surfaces
    assert detail["message"]["client_country"] is None

    service = GeoIPService(tmp_path / "geo.mmdb", enabled=True)
    _enable(service, monkeypatch, {GB_IP: _record("GB"), US_IP: _record("US")})
    client.app.dependency_overrides[CoreContainer.geoip_service] = lambda: service
    try:
        with_geo = client.get(f"{API}/{message_uuid}", headers=headers).json()
        by_ip = {
            hop["ip"]: hop["country"]
            for hop in with_geo["relay_path"]
            if hop["ip"] is not None
        }
        assert by_ip == {GB_IP: "GB", "10.0.0.5": None, US_IP: "US"}
        assert with_geo["originating_ip"] == GB_IP
        assert with_geo["message"]["client_country"] == "US"
    finally:
        client.app.dependency_overrides.pop(CoreContainer.geoip_service, None)

    # Turning the feature back off quiets old messages too (lookup is at
    # request time, never baked into the hop rows).
    again = client.get(f"{API}/{message_uuid}", headers=headers).json()
    assert all(hop["country"] is None for hop in again["relay_path"])
    assert again["originating_ip"] == GB_IP
