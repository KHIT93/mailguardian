"""Message API tests: browsing, preview, download and operator actions."""

import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

import mailguardian.api.v1.messages as messages_module
from mailguardian.api.deps import (
    get_rspamd_client,
    get_rspamd_controller_client,
)
from mailguardian.config import Settings
from mailguardian.models import Message, MessageTransportEntry
from mailguardian.services import ingestion
from mailguardian.services.rspamd import RspamdCheckResult, RspamdSymbol
from tests.test_auth import auth_headers, bootstrap, login

API = "/api/v1/messages"

SessionFn = Callable[[AsyncSession], Awaitable[Any]]

RAW_QUARANTINE = (
    b"From: spammer@example.net\r\n"
    b"Subject: Spammy offer\r\n"
    b"Content-Type: text/html; charset=utf-8\r\n"
    b"\r\n"
    b"<html><body><script>alert('xss')</script>"
    b"<a href='http://evil.example'>click</a>hello</body></html>\r\n"
)
RAW_DELIVERED = (
    b"From: friend@example.net\r\nSubject: Quarterly report\r\n\r\nSee attached.\r\n"
)


class FakeRspamd:
    def __init__(self, *, learn_ok: bool = True, action: str = "add header") -> None:
        self.learn_ok = learn_ok
        self.action = action
        self.calls: list[str] = []

    async def learn_spam(self, raw: bytes, **kwargs: Any) -> bool:
        self.calls.append("learn_spam")
        return self.learn_ok

    async def learn_ham(self, raw: bytes, **kwargs: Any) -> bool:
        self.calls.append("learn_ham")
        return self.learn_ok

    async def check_v2(self, raw: bytes, **kwargs: Any) -> RspamdCheckResult:
        self.calls.append("check_v2")
        return RspamdCheckResult(
            action=self.action,
            score=1.2,
            required_score=15.0,
            symbols={"SYM": RspamdSymbol(name="sym", score=1.0)},
        )


def scan_result(action: str) -> RspamdCheckResult:
    return RspamdCheckResult(
        action=action,
        score=8.0,
        required_score=15.0,
        symbols={
            "BAYES_SPAM": RspamdSymbol(
                name="Bayes spam", score=4.0, description="Learned as spam"
            ),
            "MX_MISSING": RspamdSymbol(name="No MX", score=1.0),
        },
    )


def setup_env(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> tuple[Settings, FakeRspamd, str, list[int]]:
    """Wire test settings + fake Rspamd into the API; seed two messages.

    Returns (settings, fake_rspamd, admin_token, [quarantined_id, delivered_id]).
    """
    script = tmp_path / "sendmail"
    script.write_text(
        '#!/bin/sh\necho "$@" > "$(dirname "$0")/sendmail.args"\ncat > /dev/null\nexit 0\n'
    )
    script.chmod(0o755)
    settings = Settings(
        _env_file=None,
        message_store_dir=str(tmp_path / "store"),
        sendmail_path=str(script),
    )
    monkeypatch.setattr(messages_module, "get_settings", lambda: settings)

    bootstrap(client)
    token = login(client).json()["token"]
    fake = FakeRspamd()
    # mark spam/ham are controller commands; release re-scans via the
    # normal worker — both are overridden with the same fake.
    client.app.dependency_overrides[get_rspamd_client] = lambda: fake
    client.app.dependency_overrides[get_rspamd_controller_client] = lambda: fake

    async def seed(session: AsyncSession) -> list[int]:
        quarantined = await ingestion.register_message(
            session,
            settings=settings,
            sender="spammer@example.net",
            recipients=["victim@example.org"],
            client_ip="203.0.113.7",
            client_hostname="mail.example.net",
            headers=[("From", "spammer@example.net"), ("Subject", "Spammy offer")],
            raw=RAW_QUARANTINE,
            result=scan_result("quarantine"),
            queue_id="3F2A1B9C4D5E",
        )
        delivered = await ingestion.register_message(
            session,
            settings=settings,
            sender="friend@example.net",
            recipients=["victim@example.org"],
            client_ip=None,
            client_hostname=None,
            headers=[("From", "friend@example.net"), ("Subject", "Quarterly report")],
            raw=RAW_DELIVERED,
            result=scan_result("no action"),
            queue_id=None,
        )
        return [str(quarantined.uuid), str(delivered.uuid)]

    ids = run_db(seed)
    return settings, fake, token, ids


def test_list_filters_and_pagination(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    _, _, token, (quarantined, delivered) = setup_env(client, tmp_path, monkeypatch, run_db)
    headers = auth_headers(token)

    page = client.get(API, headers=headers).json()
    assert page["total"] == 2
    assert {m["uuid"] for m in page["items"]} == {quarantined, delivered}
    assert {m["verdict"] for m in page["items"]} == {"quarantine", "deliver"}
    assert all(m["stored"] for m in page["items"])

    only_quarantine = client.get(f"{API}?verdict=quarantine", headers=headers).json()
    assert only_quarantine["total"] == 1
    assert only_quarantine["items"][0]["uuid"] == quarantined

    found = client.get(f"{API}?search=quarterly", headers=headers).json()
    assert found["total"] == 1
    assert found["items"][0]["uuid"] == delivered

    empty = client.get(f"{API}?verdict=reject", headers=headers).json()
    assert empty["total"] == 0

    # only the quarantined message is currently held (unreleased)
    held = client.get(
        f"{API}?verdict=quarantine&released=false", headers=headers
    ).json()
    assert held["total"] == 1
    assert held["items"][0]["uuid"] == quarantined

    # date range: an empty window excludes both
    none_in_range = client.get(
        f"{API}?received_from=2020-01-01T00:00:00Z&received_to=2020-01-02T00:00:00Z",
        headers=headers,
    ).json()
    assert none_in_range["total"] == 0

    # a wide window includes both
    wide = client.get(
        f"{API}?received_from=2020-01-01T00:00:00Z&received_to=2100-01-01T00:00:00Z",
        headers=headers,
    ).json()
    assert wide["total"] == 2


def test_detail_includes_children(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    _, _, token, (quarantined, _) = setup_env(client, tmp_path, monkeypatch, run_db)

    detail = client.get(f"{API}/{quarantined}", headers=auth_headers(token)).json()
    message = detail["message"]
    assert message["verdict"] == "quarantine"
    assert message["postfix_queue_id"] == "3F2A1B9C4D5E"
    assert [h["name"] for h in detail["headers"]] == ["From", "Subject"]
    assert detail["relay_path"] == []
    assert detail["originating_ip"] is None
    symbols = {r["symbol"]: r for r in detail["scan_reports"]}
    assert symbols["BAYES_SPAM"]["score"] == 4.0
    # ordered by score descending
    scores = [r["score"] for r in detail["scan_reports"]]
    assert scores == sorted(scores, reverse=True)
    assert detail["transport_log"] == []


def test_download_returns_eml(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    _, _, token, (quarantined, _) = setup_env(client, tmp_path, monkeypatch, run_db)

    response = client.get(f"{API}/{quarantined}/download", headers=auth_headers(token))
    assert response.status_code == 200
    assert response.content == RAW_QUARANTINE
    assert response.headers["content-type"].startswith("message/rfc822")


def test_preview_sanitizes_html(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    _, _, token, (quarantined, _) = setup_env(client, tmp_path, monkeypatch, run_db)

    preview = client.get(f"{API}/{quarantined}/preview", headers=auth_headers(token)).json()
    assert preview["html"] is not None
    assert "script" not in preview["html"]
    assert "alert" not in preview["html"]
    assert "hello" in preview["html"]
    assert 'rel="nofollow"' in preview["html"]


def test_mark_spam_and_ham(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    _, fake, token, (quarantined, delivered) = setup_env(client, tmp_path, monkeypatch, run_db)
    headers = auth_headers(token)

    marked = client.post(f"{API}/{delivered}/mark-spam", headers=headers)
    assert marked.status_code == 200
    assert marked.json()["learned"] == "spam"
    assert fake.calls == ["learn_spam"]

    ham = client.post(f"{API}/{quarantined}/mark-ham", headers=headers)
    assert ham.status_code == 200
    assert ham.json()["learned"] == "ham"
    assert fake.calls == ["learn_spam", "learn_ham"]


def test_mark_spam_reports_rspamd_failure(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    _, fake, token, (_, delivered) = setup_env(client, tmp_path, monkeypatch, run_db)
    fake.learn_ok = False

    response = client.post(f"{API}/{delivered}/mark-spam", headers=auth_headers(token))
    assert response.status_code == 502


def test_release_quarantined_message(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    settings, fake, token, (quarantined, delivered) = setup_env(
        client, tmp_path, monkeypatch, run_db
    )
    headers = auth_headers(token)

    not_quarantined = client.post(f"{API}/{delivered}/release", headers=headers)
    assert not_quarantined.status_code == 409

    released = client.post(f"{API}/{quarantined}/release", headers=headers)
    assert released.status_code == 200
    body = released.json()
    assert body["released_at"] is not None
    assert fake.calls == ["check_v2"]  # the re-scan

    sendmail_args = (tmp_path / "sendmail.args").read_text()
    assert "-f" in sendmail_args
    assert "spammer@example.net" in sendmail_args
    assert "victim@example.org" in sendmail_args

    async def check_transport(session: AsyncSession) -> list[str]:
        message = (
            await session.exec(
                select(Message).where(Message.uuid == uuid.UUID(quarantined))
            )
        ).first()
        assert message is not None
        rows = (
            await session.exec(
                select(MessageTransportEntry).where(
                    MessageTransportEntry.message_id == message.id
                )
            )
        ).all()
        return [row.event for row in rows]

    assert "released" in run_db(check_transport)


def test_resend_stored_message(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    _, fake, token, (_, delivered) = setup_env(client, tmp_path, monkeypatch, run_db)

    response = client.post(f"{API}/{delivered}/resend", headers=auth_headers(token))
    assert response.status_code == 200
    assert "check_v2" not in fake.calls  # no re-scan on resend

    sendmail_args = (tmp_path / "sendmail.args").read_text()
    assert "friend@example.net" in sendmail_args


def test_missing_message_actions_404(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    _, _, token, _ = setup_env(client, tmp_path, monkeypatch, run_db)
    headers = auth_headers(token)

    assert client.get(f"{API}/{uuid.uuid4()}", headers=headers).status_code == 404
    assert client.post(f"{API}/{uuid.uuid4()}/resend", headers=headers).status_code == 404
    assert client.get(f"{API}/{uuid.uuid4()}/download", headers=headers).status_code == 404


def test_domain_scoped_browsing(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    """Members browse only their domains' mail; everything else 404s."""
    from tests.test_auth import PASSWORD

    _, _, token, _ = setup_env(client, tmp_path, monkeypatch, run_db)
    headers = auth_headers(token)

    # two domains; the member belongs to alpha, the domain admin to alpha
    alpha_uuid = client.post(
        "/api/v1/domains", json={"name": "alpha.example"}, headers=headers
    ).json()["uuid"]
    beta_uuid = client.post(
        "/api/v1/domains", json={"name": "beta.example"}, headers=headers
    ).json()["uuid"]

    def attach(email: str, domain_uuid: str, is_admin: bool) -> str:
        created = client.post(
            "/api/v1/users",
            json={"email": email, "password": PASSWORD},
            headers=headers,
        ).json()
        client.post(
            f"/api/v1/domains/{domain_uuid}/members",
            json={"user_uuid": created["uuid"], "is_admin": is_admin},
            headers=headers,
        )
        return login(client, email).json()["token"]

    member_token = attach("member@alpha.example", alpha_uuid, False)
    member_headers = auth_headers(member_token)

    settings = Settings(
        _env_file=None,
        message_store_dir=str(tmp_path / "store"),
        sendmail_path=str(tmp_path / "sendmail"),
    )

    async def seed(session: AsyncSession) -> dict[str, str]:
        alpha = await ingestion.register_message(
            session,
            settings=settings,
            sender="someone@alpha.example",
            recipients=["postmaster@alpha.example"],
            client_ip=None,
            client_hostname=None,
            headers=[("Subject", "Alpha mail")],
            raw=RAW_DELIVERED,
            result=scan_result("no action"),
            queue_id=None,
        )
        beta = await ingestion.register_message(
            session,
            settings=settings,
            sender="someone@beta.example",
            recipients=["postmaster@beta.example"],
            client_ip=None,
            client_hostname=None,
            headers=[("Subject", "Beta mail")],
            raw=RAW_DELIVERED,
            result=scan_result("no action"),
            queue_id=None,
        )
        return {"alpha": str(alpha.uuid), "beta": str(beta.uuid)}

    ids = run_db(seed)

    # the member sees alpha's mail only — beta's is invisible
    page = client.get(API, headers=member_headers).json()
    assert page["total"] == 1
    assert page["items"][0]["uuid"] == ids["alpha"]

    assert client.get(f"{API}/{ids['beta']}", headers=member_headers).status_code == 404
    assert (
        client.get(f"{API}?domain_uuid={beta_uuid}", headers=member_headers).status_code
        == 404
    )

    # acting on a foreign message also reads as missing
    assert (
        client.post(f"{API}/{ids['beta']}/mark-ham", headers=member_headers).status_code
        == 404
    )

    # a user without any domain sees an empty page, not a forbidden one
    client.post(
        "/api/v1/users",
        json={"email": "lonely@example.org", "password": PASSWORD},
        headers=headers,
    )
    lonely_token = login(client, "lonely@example.org").json()["token"]
    empty = client.get(API, headers=auth_headers(lonely_token)).json()
    assert empty == {"items": [], "total": 0, "limit": 50, "offset": 0}

    # search now also matches recipients and queue ids (for the palette)
    async def with_queue_id(session: AsyncSession) -> None:
        message = (
            await session.exec(select(Message).where(Message.uuid == uuid.UUID(ids["alpha"])))
        ).first()
        assert message is not None
        message.postfix_queue_id = "A17FD29C55"
        message.score = None  # unscanned: sorting keeps these last
        session.add(message)

    run_db(with_queue_id)
    admin_headers = auth_headers(token)
    by_queue = client.get(f"{API}?search=A17FD29C55", headers=admin_headers).json()
    assert by_queue["total"] == 1
    assert by_queue["items"][0]["uuid"] == ids["alpha"]
    by_recipient = client.get(
        f"{API}?search=postmaster@beta", headers=admin_headers
    ).json()
    assert by_recipient["total"] == 1
    assert by_recipient["items"][0]["uuid"] == ids["beta"]

    # server-side sorting: highest score first, unscanned (null) last
    by_score = client.get(
        f"{API}?sort=score&order=desc&limit={len(ids) + 2}", headers=admin_headers
    ).json()
    scores = [m["score"] for m in by_score["items"]]
    ranked = [s for s in scores if s is not None]
    assert ranked == sorted(ranked, reverse=True)
    assert scores[-1] is None

    # bulk delete removes what is in scope and reports the rest missing
    assert (
        client.post(
            f"{API}/bulk-delete",
            json={"uuids": [ids["alpha"], ids["beta"]]},
            headers=member_headers,
        ).json()
        == {"deleted": [ids["alpha"]], "missing": [ids["beta"]]}
    )


def test_bulk_delete_removes_records_and_files(
    client: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: SessionFn,
) -> None:
    settings, _, token, (quarantined, delivered) = setup_env(
        client, tmp_path, monkeypatch, run_db
    )
    headers = auth_headers(token)

    from sqlmodel import select as sqlmodel_select

    async def stored_path(session: AsyncSession) -> str | None:
        from mailguardian.models import Message

        message = (
            await session.exec(
                sqlmodel_select(Message).where(Message.uuid == uuid.UUID(quarantined))
            )
        ).first()
        return message.stored_path if message else None

    relative = run_db(stored_path)
    stored_file = tmp_path / "store" / relative
    assert stored_file.is_file()

    unknown = str(uuid.uuid4())
    response = client.post(
        f"{API}/bulk-delete",
        json={"uuids": [quarantined, unknown]},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["deleted"] == [quarantined]
    assert body["missing"] == [unknown]

    # the row, its children and the stored EML are gone
    assert client.get(f"{API}/{quarantined}", headers=headers).status_code == 404
    assert not stored_file.exists()
    remaining = client.get(API, headers=headers).json()
    assert remaining["total"] == 1
    assert remaining["items"][0]["uuid"] == delivered

    # the operator action is audit-logged once
    log = client.get("/api/v1/audit-log?action=message.bulk_deleted", headers=headers)
    entries = log.json()
    assert len(entries) == 1
    assert entries[0]["detail"]["deleted"] == [quarantined]
    assert entries[0]["detail"]["missing"] == 1
