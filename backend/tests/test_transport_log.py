"""Transport Log viewer tests."""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import Message, MessageTransportEntry
from mailguardian.utils import utcnow
from tests.test_auth import auth_headers, bootstrap

API = "/api/v1/transport-log"

SessionFn = Callable[[AsyncSession], Awaitable[Any]]


def seed_entries(run_db: SessionFn) -> dict[str, Any]:
    """Two correlated entries, one uncorrelated relay attempt."""

    async def seed(session: AsyncSession) -> dict[str, Any]:
        message = Message(
            sender="spammer@example.net",
            recipients=["victim@example.org"],
            verdict="quarantine",
            postfix_queue_id="3F2A1B9C4D5E",
        )
        session.add(message)
        await session.flush()
        session.add(
            MessageTransportEntry(
                message_id=message.id,
                postfix_queue_id="3F2A1B9C4D5E",
                event="deferred",
                detail="connect to example.org[203.0.113.1]:25: Connection refused",
            )
        )
        session.add(
            MessageTransportEntry(
                message_id=message.id,
                postfix_queue_id="3F2A1B9C4D5E",
                event="released",
                detail="re-scan action=no action",
            )
        )
        session.add(
            MessageTransportEntry(
                message_id=None,
                postfix_queue_id="9Z8Y7X",
                event="bounced",
                detail="unknown user",
                occurred_at=utcnow() - timedelta(hours=2),
            )
        )
        return {"message_uuid": str(message.uuid)}

    return run_db(seed)


def test_lists_full_log_with_correlation(client: TestClient, run_db: SessionFn) -> None:
    token = bootstrap(client)["token"]
    seeded = seed_entries(run_db)

    page = client.get(API, headers=auth_headers(token)).json()
    assert page["total"] == 3
    # newest first; correlated entries carry the message handle
    by_event = {e["event"]: e for e in page["items"]}
    assert by_event["deferred"]["message_uuid"] == seeded["message_uuid"]
    assert by_event["bounced"]["message_uuid"] is None
    assert by_event["bounced"]["postfix_queue_id"] == "9Z8Y7X"


def test_filters_by_queue_and_event(client: TestClient, run_db: SessionFn) -> None:
    token = bootstrap(client)["token"]
    seed_entries(run_db)
    headers = auth_headers(token)

    by_queue = client.get(f"{API}?queue_id=9Z8Y7X", headers=headers).json()
    assert by_queue["total"] == 1
    assert by_queue["items"][0]["event"] == "bounced"

    by_event = client.get(f"{API}?event=released", headers=headers).json()
    assert by_event["total"] == 1
    assert "re-scan" in by_event["items"][0]["detail"]

    empty = client.get(f"{API}?queue_id=nope", headers=headers).json()
    assert empty["total"] == 0


def test_transport_log_requires_admin(client: TestClient) -> None:
    bootstrap(client)
    assert client.get(API).status_code == 401
