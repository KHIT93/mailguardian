"""CLI companion tests: profile auth, JSON output, groups and errors.

The CLI talks to the real FastAPI app in-process through the test
client, so command wiring, request shapes, bearer auth, audit entries
and output formats are all exercised together.
"""

import json
import stat
import tomllib
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlmodel.ext.asyncio.session import AsyncSession
from typer.testing import CliRunner, Result

import mailguardian.api.v1.dashboard as dashboard_module
import mailguardian.cli.client as cli_client
from mailguardian.api.deps import get_rspamd_controller_client
from mailguardian.cli import app as cli_app
from mailguardian.config import get_settings
from mailguardian.services import outbound
from mailguardian.services.rspamd import (
    RspamdActionThreshold,
    RspamdStat,
    RspamdStatfile,
    RspamdSymbolDef,
)
from mailguardian.services.system import CommandResult
from tests.test_auth import PASSWORD, auth_headers, bootstrap, enable_totp
from tests.test_message_api import RAW_QUARANTINE, setup_env

API = "/api/v1"


@pytest.fixture
def run_cli(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[CliRunner]:
    """A runner whose CLI profile points at the in-process test client."""
    config_file = tmp_path / "cli.toml"
    monkeypatch.setenv("MG_CLI_CONFIG_FILE", str(config_file))
    # A developer's backend/.env may carry MG_CLI_URL/MG_CLI_TOKEN for
    # their own mgctl use; pydantic-settings reads that file, and
    # ``delenv`` cannot touch it. Present-but-empty process env vars win
    # over the file, and empty is falsy — so the profile (or an explicit
    # setenv in a test) stays the only token source in here.
    monkeypatch.setenv("MG_CLI_URL", "")
    monkeypatch.setenv("MG_CLI_TOKEN", "")
    monkeypatch.setattr(cli_client, "_new_http_client", lambda url: client)
    monkeypatch.setattr(cli_client.ApiClient, "close", lambda self: None)
    get_settings.cache_clear()
    yield CliRunner()
    get_settings.cache_clear()


def write_profile(config_file: Path, token: str) -> None:
    config_file.write_text(
        f'url = "http://testserver"\ntoken = "{token}"\n', encoding="utf-8"
    )


def invoke_json(runner: CliRunner, *args: str) -> object:
    result = runner.invoke(cli_app, ["--json", *args])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_login_whoami_token_list_and_logout(
    client: TestClient, run_cli: CliRunner, tmp_path: Path
) -> None:
    bootstrap(client)
    config_file = tmp_path / "cli.toml"

    login: Result = run_cli.invoke(
        cli_app,
        [
            "login",
            "--url",
            "http://testserver",
            "--email",
            "root@example.org",
            "--password",
            PASSWORD,
        ],
    )
    assert login.exit_code == 0, login.output
    assert config_file.exists()
    assert stat.S_IMODE(config_file.stat().st_mode) == 0o600
    saved = tomllib.loads(config_file.read_text(encoding="utf-8"))
    assert saved["url"] == "http://testserver"
    assert saved["token"].startswith("mg_")

    whoami = invoke_json(run_cli, "whoami")
    assert whoami["user"]["email"] == "root@example.org"

    tokens = invoke_json(run_cli, "tokens", "list")
    assert len(tokens) == 1
    assert tokens[0]["name"].startswith("mgctl@")

    logout = invoke_json(run_cli, "logout")
    assert logout["status"] == "signed_out"
    assert not config_file.exists()

    revoked = client.get(f"{API}/auth/me", headers=auth_headers(saved["token"]))
    assert revoked.status_code == 401


def test_tokens_create_list_revoke(
    client: TestClient, run_cli: CliRunner, tmp_path: Path
) -> None:
    session_token = bootstrap(client)["token"]
    write_profile(tmp_path / "cli.toml", session_token)

    created = invoke_json(run_cli, "tokens", "create", "deploy-bot")
    assert created["name"] == "deploy-bot"
    assert created["token"].startswith("mg_")

    # The new token authenticates independently of the session token.
    me = client.get(f"{API}/auth/me", headers=auth_headers(created["token"]))
    assert me.status_code == 200

    listed = invoke_json(run_cli, "tokens", "list")
    assert [token["uuid"] for token in listed] == [created["uuid"]]

    revoked = invoke_json(
        run_cli, "tokens", "revoke", created["uuid"], "--yes"
    )
    assert revoked["status"] == "revoked"
    assert invoke_json(run_cli, "tokens", "list") == []
    assert (
        client.get(f"{API}/auth/me", headers=auth_headers(created["token"])).status_code
        == 401
    )


def test_ingestion_controls_offset_and_lifecycle(
    client: TestClient, run_cli: CliRunner, tmp_path: Path
) -> None:
    write_profile(tmp_path / "cli.toml", bootstrap(client)["token"])

    created = invoke_json(
        run_cli,
        "ingestion",
        "create",
        "--name",
        "postfix.log_ingest",
        "--interval",
        "300",
        "--payload",
        '{"offset": 0}',
    )
    assert created["name"] == "postfix.log_ingest"

    updated = invoke_json(
        run_cli, "ingestion", "offset", "postfix.log_ingest", "42"
    )
    assert updated["payload"]["offset"] == 42

    run = invoke_json(run_cli, "ingestion", "run", "postfix.log_ingest")
    assert run["status"] == "scheduled"

    disabled = invoke_json(run_cli, "ingestion", "disable", "postfix.log_ingest")
    assert disabled["enabled"] is False
    enabled = invoke_json(run_cli, "ingestion", "enable", "postfix.log_ingest")
    assert enabled["enabled"] is True

    interval = invoke_json(
        run_cli, "ingestion", "interval", "postfix.log_ingest", "120"
    )
    assert interval["interval_seconds"] == 120

    listed = invoke_json(run_cli, "ingestion", "list")
    assert [task["name"] for task in listed] == ["postfix.log_ingest"]

    invoke_json(
        run_cli,
        "ingestion",
        "create",
        "--name",
        "sessions.cleanup",
        "--interval",
        "300",
    )
    wrong_task = run_cli.invoke(
        cli_app,
        ["--json", "ingestion", "offset", "sessions.cleanup", "5"],
    )
    assert wrong_task.exit_code == 1
    assert "log-ingestion" in wrong_task.output


def test_policy_lists_and_confirmation(
    client: TestClient, run_cli: CliRunner, tmp_path: Path
) -> None:
    session_token = bootstrap(client)["token"]
    write_profile(tmp_path / "cli.toml", session_token)

    domain = invoke_json(run_cli, "domains", "create", "example.org")
    assert domain["name"] == "example.org"

    entry = invoke_json(
        run_cli,
        "lists",
        "add",
        "block",
        "sender",
        "spam@example.net",
        "--domain",
        "example.org",
        "--note",
        "repeat sender",
    )
    assert entry["kind"] == "block"
    entries = invoke_json(run_cli, "lists", "list", "--kind", "block")
    assert [row["value"] for row in entries] == ["spam@example.net"]

    policy = invoke_json(
        run_cli,
        "policies",
        "set",
        "example.org",
        "--reject-score",
        "9",
        "--quarantine-score",
        "5",
        "--symbol",
        "BAYES_SPAM=2.5",
    )
    assert policy["domain_name"] == "example.org"
    assert policy["symbol_scores"] == {"BAYES_SPAM": 2.5}
    shown = invoke_json(run_cli, "policies", "show", "example.org")
    assert shown["reject_score"] == 9.0

    member = invoke_json(
        run_cli,
        "domains",
        "members",
        "add",
        "example.org",
        "root@example.org",
        "--domain-admin",
    )
    assert member["is_admin"] is True
    members = invoke_json(run_cli, "domains", "members", "list", "example.org")
    assert [m["user"]["email"] for m in members] == ["root@example.org"]

    # Destructive commands stop on a declined confirmation.
    declined = run_cli.invoke(
        cli_app, ["domains", "delete", "example.org"], input="n\n"
    )
    assert declined.exit_code != 0
    assert client.get(
        f"{API}/domains", headers=auth_headers(session_token)
    ).json()[0]["name"] == "example.org"

    invoke_json(
        run_cli, "lists", "remove", entry["uuid"], "--yes"
    )
    invoke_json(run_cli, "policies", "delete", "example.org", "--yes")
    invoke_json(run_cli, "domains", "delete", "example.org", "--yes")
    assert invoke_json(run_cli, "domains", "list") == []


def test_api_errors_exit_nonzero_without_traceback(
    client: TestClient, run_cli: CliRunner, tmp_path: Path
) -> None:
    write_profile(tmp_path / "cli.toml", bootstrap(client)["token"])

    missing = run_cli.invoke(
        cli_app,
        ["messages", "show", "00000000-0000-0000-0000-000000000000"],
    )
    assert missing.exit_code == 1
    assert "Error: Message not found" in missing.output
    assert "Traceback" not in missing.output

    missing_json = run_cli.invoke(
        cli_app,
        [
            "--json",
            "messages",
            "show",
            "00000000-0000-0000-0000-000000000000",
        ],
    )
    assert missing_json.exit_code == 1
    assert json.loads(missing_json.output)["error"] == "Message not found"


def test_json_list_commands_emit_valid_json(
    client: TestClient, run_cli: CliRunner, tmp_path: Path
) -> None:
    write_profile(tmp_path / "cli.toml", bootstrap(client)["token"])

    assert invoke_json(run_cli, "messages", "list") == {
        "items": [],
        "total": 0,
        "limit": 50,
        "offset": 0,
    }
    assert invoke_json(run_cli, "domains", "list") == []
    assert isinstance(invoke_json(run_cli, "queue", "list")["available"], bool)
    stats = invoke_json(run_cli, "stats", "summary")
    assert stats["users_total"] == 1


def test_login_with_totp_prompt_and_recovery_code(
    client: TestClient, run_cli: CliRunner, tmp_path: Path
) -> None:
    token = bootstrap(client)["token"]
    secret, recovery_codes = enable_totp(client, token)
    config_file = tmp_path / "cli.toml"

    prompted: Result = run_cli.invoke(
        cli_app,
        [
            "login",
            "--url",
            "http://testserver",
            "--email",
            "root@example.org",
            "--password",
            PASSWORD,
        ],
        input=f"{pyotp.TOTP(secret).now()}\n",
    )
    assert prompted.exit_code == 0, prompted.output
    assert config_file.exists()
    whoami = invoke_json(run_cli, "whoami")
    assert whoami["user"]["totp_enabled"] is True
    invoke_json(run_cli, "logout")

    recovery: Result = run_cli.invoke(
        cli_app,
        [
            "login",
            "--url",
            "http://testserver",
            "--email",
            "root@example.org",
            "--password",
            PASSWORD,
            "--recovery-code",
            recovery_codes[0],
        ],
    )
    assert recovery.exit_code == 0, recovery.output
    assert invoke_json(run_cli, "whoami")["user"]["email"] == "root@example.org"


def test_env_overrides_work_without_a_profile(
    client: TestClient,
    run_cli: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = bootstrap(client)["token"]
    monkeypatch.setenv("MG_CLI_URL", "http://testserver")
    monkeypatch.setenv("MG_CLI_TOKEN", token)
    get_settings.cache_clear()

    assert invoke_json(run_cli, "whoami")["user"]["email"] == "root@example.org"

    # Logout refuses to pretend it revoked a token it only sees in the env.
    blocked = run_cli.invoke(cli_app, ["logout"])
    assert blocked.exit_code == 1
    assert "MG_CLI_TOKEN" in blocked.output


def test_message_commands(
    client: TestClient,
    run_cli: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_db: Callable[[Callable[[AsyncSession], Awaitable[Any]]], Any],
) -> None:
    _, _, token, (quarantined, delivered) = setup_env(
        client, tmp_path, monkeypatch, run_db
    )
    write_profile(tmp_path / "cli.toml", token)

    found = invoke_json(run_cli, "messages", "list", "--search", "Spammy offer")
    assert found["total"] == 1
    assert found["items"][0]["uuid"] == quarantined
    human_list = run_cli.invoke(cli_app, ["messages", "list"])
    assert human_list.exit_code == 0
    assert "Messages (2 total)" in human_list.output

    detail = invoke_json(run_cli, "messages", "show", quarantined)
    assert detail["message"]["uuid"] == quarantined
    assert [header["name"] for header in detail["headers"]] == ["From", "Subject"]
    human_show = run_cli.invoke(cli_app, ["messages", "show", quarantined])
    assert human_show.exit_code == 0
    assert quarantined in human_show.output
    assert "Scan report" in human_show.output

    preview = invoke_json(run_cli, "messages", "preview", quarantined)
    assert "hello" in preview["html"]
    assert "script" not in preview["html"]
    human_preview = run_cli.invoke(
        cli_app, ["messages", "preview", quarantined, "--html"]
    )
    assert human_preview.exit_code == 0
    assert "hello" in human_preview.output

    destination = tmp_path / "out.eml"
    downloaded = invoke_json(
        run_cli,
        "messages",
        "download",
        quarantined,
        "-o",
        str(destination),
    )
    assert downloaded["bytes"] == len(RAW_QUARANTINE)
    assert destination.read_bytes() == RAW_QUARANTINE

    assert invoke_json(run_cli, "messages", "mark-spam", delivered)["learned"] == "spam"
    assert invoke_json(run_cli, "messages", "mark-ham", quarantined)["learned"] == "ham"
    resent = invoke_json(run_cli, "messages", "resend", delivered)
    assert resent["uuid"] == delivered
    released = invoke_json(run_cli, "messages", "release", quarantined)
    assert released["released_at"] is not None

    unknown = "00000000-0000-0000-0000-000000000001"
    deleted = invoke_json(
        run_cli, "messages", "delete", delivered, unknown, "--yes"
    )
    assert deleted["deleted"] == [delivered]
    assert deleted["missing"] == [unknown]


def stub_host_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> list[list[str]]:
    """Stub the system command seam; return every invocation."""
    calls: list[list[str]] = []

    async def fake_run_command(
        args: list[str], *, _timeout: float = 5.0
    ) -> CommandResult:
        calls.append(args)
        if args[0].endswith("postqueue"):
            return CommandResult(
                code=0,
                output=(
                    '{"queue_name":"deferred","queue_id":"3F2A1B9C4D5E",'
                    '"arrival_time":1766000000.5,"message_size":2048,'
                    '"sender":"spammer@example.net","recipients":['
                    '{"address":"victim@example.org","delay_reason":"connection refused"}]}'
                ),
            )
        if args[0].endswith("postconf"):
            return CommandResult(code=0, output="3.10.4")
        if args[0].endswith("clamscan"):
            return CommandResult(code=0, output="ClamAV 1.4.2/27310")
        if args[0].endswith("postsuper"):
            return CommandResult(code=0, output=f"{args[-1]}: ok")
        return CommandResult(code=0, output="active")

    monkeypatch.setattr(dashboard_module.system, "run_command", fake_run_command)
    return calls


def test_queue_commands(
    client: TestClient,
    run_cli: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_profile(tmp_path / "cli.toml", bootstrap(client)["token"])
    calls = stub_host_commands(monkeypatch)

    page = invoke_json(run_cli, "queue", "list")
    assert page["available"] is True
    assert page["items"][0]["queue_id"] == "3F2A1B9C4D5E"
    human = run_cli.invoke(cli_app, ["queue", "list"])
    assert human.exit_code == 0
    assert "Postfix queue" in human.output
    assert "3F2A1B9C4D5E" in human.output

    for action in ("hold", "release", "requeue"):
        result = invoke_json(run_cli, "queue", action, "3F2A1B9C4D5E")
        assert result == {
            "queue_id": "3F2A1B9C4D5E",
            "action": action,
            "output": "3F2A1B9C4D5E: ok",
        }
    delete_result = invoke_json(
        run_cli, "queue", "delete", "3F2A1B9C4D5E", "--yes"
    )
    assert delete_result["action"] == "delete"

    flags = [args[1] for args in calls if args[0].endswith("postsuper")]
    assert flags == ["-h", "-H", "-r", "-d"]


def test_admin_domains_users_and_nodes(
    client: TestClient, run_cli: CliRunner, tmp_path: Path
) -> None:
    write_profile(tmp_path / "cli.toml", bootstrap(client)["token"])

    created_domain = invoke_json(run_cli, "domains", "create", "example.org")
    assert created_domain["name"] == "example.org"
    updated_domain = invoke_json(
        run_cli,
        "domains",
        "update",
        "example.org",
        "--name",
        "renamed.example",
        "--outbound",
        "--allowed-outbound-ip",
        "10.0.0.1",
    )
    assert updated_domain["name"] == "renamed.example"
    assert updated_domain["outbound_enabled"] is True
    assert updated_domain["allowed_outbound_ips"] == ["10.0.0.1"]
    cleared = invoke_json(
        run_cli,
        "domains",
        "update",
        "renamed.example",
        "--no-outbound",
        "--clear-outbound-ips",
    )
    assert cleared["outbound_enabled"] is False
    assert cleared["allowed_outbound_ips"] == []
    shown_domain = invoke_json(run_cli, "domains", "show", "renamed.example")
    assert shown_domain["uuid"] == created_domain["uuid"]
    human_domains = run_cli.invoke(cli_app, ["domains", "list"])
    assert human_domains.exit_code == 0
    assert "Domains" in human_domains.output

    created_user = invoke_json(
        run_cli,
        "users",
        "create",
        "bob@example.org",
        "--password",
        "secret-pw-123",
        "--name",
        "Bob",
    )
    assert created_user["email"] == "bob@example.org"
    emails = [user["email"] for user in invoke_json(run_cli, "users", "list")]
    assert emails == ["root@example.org", "bob@example.org"]
    admins = invoke_json(run_cli, "users", "list", "--admin")
    assert [user["email"] for user in admins] == ["root@example.org"]
    regular = invoke_json(run_cli, "users", "list", "--no-admin")
    assert [user["email"] for user in regular] == ["bob@example.org"]
    shown_user = invoke_json(run_cli, "users", "show", "bob@example.org")
    assert shown_user["name"] == "Bob"

    invoke_json(
        run_cli, "domains", "members", "add", "renamed.example", "bob@example.org"
    )
    memberships = invoke_json(run_cli, "users", "domains", "bob@example.org")
    assert [entry["domain_name"] for entry in memberships] == ["renamed.example"]
    updated_user = invoke_json(
        run_cli,
        "users",
        "update",
        "bob@example.org",
        "--name",
        "Bobby",
        "--admin",
        "--password",
        "new-secret-123",
    )
    assert updated_user["name"] == "Bobby"
    assert updated_user["is_admin"] is True
    inactive = invoke_json(
        run_cli, "users", "update", "bob@example.org", "--inactive"
    )
    assert inactive["is_active"] is False
    active = invoke_json(run_cli, "users", "update", "bob@example.org", "--active")
    assert active["is_active"] is True
    assert (
        invoke_json(run_cli, "users", "reset-totp", "bob@example.org", "--yes")[
            "status"
        ]
        == "totp_reset"
    )
    assert (
        invoke_json(run_cli, "users", "reset-passkeys", "bob@example.org", "--yes")[
            "status"
        ]
        == "passkeys_reset"
    )
    deactivated = invoke_json(
        run_cli, "users", "deactivate", "bob@example.org", "--yes"
    )
    assert deactivated["status"] == "deactivated"
    assert (
        invoke_json(run_cli, "users", "show", "bob@example.org")["is_active"] is False
    )
    invoke_json(
        run_cli,
        "domains",
        "members",
        "remove",
        "renamed.example",
        "bob@example.org",
        "--yes",
    )
    assert invoke_json(
        run_cli, "domains", "members", "list", "renamed.example"
    ) == []

    node = invoke_json(
        run_cli,
        "nodes",
        "create",
        "mx1.example.org",
        "--address",
        "10.0.0.1",
        "--version",
        "1.2.3",
    )
    assert node["hostname"] == "mx1.example.org"
    assert [entry["hostname"] for entry in invoke_json(run_cli, "nodes", "list")] == [
        "mx1.example.org"
    ]
    shown_node = invoke_json(run_cli, "nodes", "show", "mx1.example.org")
    assert shown_node["uuid"] == node["uuid"]
    human_nodes = run_cli.invoke(cli_app, ["nodes", "list"])
    assert human_nodes.exit_code == 0
    assert "Nodes" in human_nodes.output


class ReportController:
    """Stand-in Rspamd controller for symbols, thresholds, learn and status."""

    async def ping(self) -> bool:
        return True

    async def stat(self) -> RspamdStat:
        return RspamdStat(
            version="3.10.0",
            scanned=21,
            learned=7,
            statfiles=[
                RspamdStatfile(symbol="BAYES_SPAM", revision=5),
                RspamdStatfile(symbol="BAYES_HAM", revision=2),
            ],
        )

    async def symbols(self) -> list[RspamdSymbolDef]:
        return [
            RspamdSymbolDef(
                group="bayes",
                symbol="BAYES_SPAM",
                weight=3.0,
                description="Bayes spam",
            )
        ]

    async def action_thresholds(self) -> list[RspamdActionThreshold]:
        return [RspamdActionThreshold(action="quarantine", value=6.0)]

    async def aclose(self) -> None:
        return None


def test_report_commands_and_status(
    client: TestClient,
    run_cli: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_profile(tmp_path / "cli.toml", bootstrap(client)["token"])
    stub_host_commands(monkeypatch)
    client.app.dependency_overrides[get_rspamd_controller_client] = (
        lambda: ReportController()
    )
    invoke_json(run_cli, "domains", "create", "example.org")

    summary = invoke_json(run_cli, "stats", "summary")
    assert summary["users_total"] == 1
    assert summary["domains_total"] == 1
    volumes = invoke_json(run_cli, "stats", "volumes", "--days", "7")
    assert len(volumes) == 7
    assert all("date" in point for point in volumes)
    hourly = invoke_json(run_cli, "stats", "hourly", "--hours", "24")
    assert len(hourly) == 24
    assert invoke_json(run_cli, "stats", "verdicts", "--days", "7") == []
    domain_stats = invoke_json(run_cli, "stats", "domains", "--days", "7")
    assert [(row["domain_name"], row["total"]) for row in domain_stats] == [
        ("example.org", 0)
    ]
    assert isinstance(invoke_json(run_cli, "stats", "countries"), list)
    assert (
        invoke_json(
            run_cli, "stats", "symbols", "--days", "7", "--domain", "example.org"
        )
        == []
    )

    audit = invoke_json(run_cli, "audit", "list", "--action", "domain.create")
    assert [entry["action"] for entry in audit] == ["domain.create"]
    transport = invoke_json(run_cli, "transport", "list")
    assert transport == {"items": [], "total": 0, "limit": 50, "offset": 0}

    groups = invoke_json(run_cli, "symbols", "list")
    assert groups[0]["group"] == "bayes"
    assert groups[0]["rules"][0]["symbol"] == "BAYES_SPAM"
    thresholds = invoke_json(run_cli, "symbols", "thresholds")
    assert thresholds == {"actions": [{"action": "quarantine", "value": 6.0}]}
    learn = invoke_json(run_cli, "learn", "stats")
    assert learn == {
        "rspamd_version": "3.10.0",
        "learned_total": 7,
        "scanned_total": 21,
        "spam_revision": 5,
        "ham_revision": 2,
    }

    status = invoke_json(run_cli, "status")
    by_name = {service["name"]: service for service in status["services"]}
    assert by_name["backend"]["up"] is True
    assert by_name["rspamd"]["version"] == "3.10.0"
    assert by_name["postfix"]["version"] == "3.10.4"
    assert set(status["load"]) == {"1", "5", "15"}
    human_status = run_cli.invoke(cli_app, ["status"])
    assert human_status.exit_code == 0
    assert "Services" in human_status.output
    assert "Load average" in human_status.output


def test_notify_transports_and_test_send(
    client: TestClient,
    run_cli: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_profile(tmp_path / "cli.toml", bootstrap(client)["token"])
    # A developer's backend/.env may configure a transport (Mailpit for
    # the preview script); discovery is asserted against the isolated
    # defaults, not whatever the local machine happens to run.
    from mailguardian.api.v1 import notifications as notifications_api
    from mailguardian.config import Settings

    monkeypatch.setattr(
        notifications_api, "get_settings", lambda: Settings(_env_file=None)
    )

    transports = invoke_json(run_cli, "notify", "transports")
    by_name = {item["name"]: item for item in transports}
    assert set(by_name) == {"local", "smtp", "sendgrid", "webhook"}
    assert by_name["local"]["available"] is True
    assert by_name["smtp"]["available"] is False

    human = run_cli.invoke(cli_app, ["notify", "transports"])
    assert human.exit_code == 0, human.output
    assert "Outbound transports" in human.output
    assert "MG_NOTIFY_SMTP_HOST" in human.output

    async def fake_send(*_args: Any) -> str:
        return "local"

    monkeypatch.setattr(outbound, "send_notification", fake_send)
    sent = invoke_json(run_cli, "notify", "test", "alice@example.org")
    assert sent == {"transport": "local", "recipient": "alice@example.org"}


def test_notify_classes_lists_the_catalogue(
    client: TestClient,
    run_cli: CliRunner,
    tmp_path: Path,
) -> None:
    write_profile(tmp_path / "cli.toml", bootstrap(client)["token"])

    classes = invoke_json(run_cli, "notify", "classes")
    by_key = {item["key"]: item for item in classes}
    assert set(by_key) == {
        "security.account_change",
        "security.signin_alert",
        "system.alert",
        "node.offline",
        "quarantine.digest",
        "test.message",
    }
    assert by_key["security.account_change"]["policy"] == "always-on"
    assert by_key["quarantine.digest"]["setting"] == "MG_NOTIFY_DIGEST_ENABLED"
    assert by_key["test.message"]["status"] == "active"

    human = run_cli.invoke(cli_app, ["notify", "classes"])
    assert human.exit_code == 0, human.output
    assert "Notification catalogue" in human.output
    assert "MG_NOTIFY_DIGEST_ENABLED" in human.output


def test_notify_log_lists_the_delivery_log(
    client: TestClient,
    run_cli: CliRunner,
    run_db: Any,
    tmp_path: Path,
) -> None:
    from datetime import UTC, datetime

    from mailguardian.config import Settings
    from mailguardian.services import outbox as outbox_service
    from mailguardian.services.notification_templates import AccountChangeContext

    async def _seed(db: Any) -> object:
        return await outbox_service.enqueue(
            db,
            Settings(_env_file=None, notify_from="MailGuardian <mg@example.org>"),
            notification_class="security.account_change",
            context=AccountChangeContext(
                summary="Your password was changed",
                when=datetime(2026, 12, 29, 14, 3, tzinfo=UTC),
            ),
            recipients=["alice@example.org"],
        )

    write_profile(tmp_path / "cli.toml", bootstrap(client)["token"])
    rows = run_db(_seed)
    assert len(rows) == 1

    entries = invoke_json(run_cli, "notify", "log")
    assert len(entries) == 1
    assert entries[0]["notification_class"] == "security.account_change"
    assert entries[0]["recipient"] == "alice@example.org"
    assert entries[0]["status"] == "pending"

    filtered = invoke_json(run_cli, "notify", "log", "--status", "sent")
    assert filtered == []

    human = run_cli.invoke(cli_app, ["notify", "log"])
    assert human.exit_code == 0, human.output
    assert "Notification delivery log" in human.output
    assert "alice@example.org" in human.output


def test_notify_digest_test(
    client: TestClient,
    run_cli: CliRunner,
    run_db: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import timedelta

    from mailguardian.api.v1 import notifications as notifications_api
    from mailguardian.config import Settings as AppSettings
    from mailguardian.models import Message
    from mailguardian.utils import utcnow as app_utcnow

    token = bootstrap(client)["token"]
    write_profile(tmp_path / "cli.toml", token)
    enabled = AppSettings(_env_file=None, notify_digest_enabled=True)
    monkeypatch.setattr(notifications_api, "get_settings", lambda: enabled)

    async def _hold(session: Any) -> None:
        session.add(
            Message(
                verdict="quarantine",
                sender="x@example.org",
                recipients=["root@example.org"],
                subject="Held",
                created_at=app_utcnow() - timedelta(hours=1),
                received_at=app_utcnow() - timedelta(hours=1),
            )
        )

    run_db(_hold)

    result = invoke_json(run_cli, "notify", "digest-test", "root@example.org")
    assert result == {"recipient": "root@example.org", "held": 1}

    human = run_cli.invoke(cli_app, ["notify", "digest-test", "root@example.org"])
    assert human.exit_code == 0, human.output
    assert "1 held message" in human.output


def test_policies_set_quarantine_retention(
    client: TestClient,
    run_cli: CliRunner,
    tmp_path: Path,
) -> None:
    token = bootstrap(client)["token"]
    write_profile(tmp_path / "cli.toml", token)
    created = client.post(
        "/api/v1/domains", json={"name": "retention.example"}, headers=auth_headers(token)
    )
    assert created.status_code == 201, created.text

    policy = invoke_json(
        run_cli,
        "policies",
        "set",
        "retention.example",
        "--quarantine-retention-days",
        "14",
    )
    assert policy["quarantine_retention_days"] == 14

    cleared = invoke_json(
        run_cli, "policies", "set", "retention.example", "--reject-score", "9"
    )
    assert cleared["quarantine_retention_days"] is None


def test_notify_alerts_ack_and_snooze(
    client: TestClient,
    run_cli: CliRunner,
    tmp_path: Path,
) -> None:
    write_profile(tmp_path / "cli.toml", bootstrap(client)["token"])

    states = invoke_json(run_cli, "notify", "alerts")
    by_check = {item["check"]: item for item in states}
    assert "service.postfix" in by_check
    assert by_check["service.postfix"]["state"] == "ok"
    assert by_check["database"]["title"] == "The console cannot reach its database"

    acked = invoke_json(run_cli, "notify", "ack", "service.postfix")
    assert acked == {"check": "service.postfix", "acked": True}
    snoozed = invoke_json(run_cli, "notify", "snooze", "service.postfix", "--minutes", "30")
    assert snoozed == {"check": "service.postfix", "minutes": 30}
    unacked = invoke_json(run_cli, "notify", "unack", "service.postfix")
    assert acked and unacked == {"check": "service.postfix", "acked": False}

    human = run_cli.invoke(cli_app, ["notify", "alerts"])
    assert human.exit_code == 0, human.output
    assert "System alert states" in human.output
    assert "service.postfix" in human.output


def test_notify_test_reports_transport_failures(
    client: TestClient,
    run_cli: CliRunner,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mailguardian.services.outbound import OutboundError

    write_profile(tmp_path / "cli.toml", bootstrap(client)["token"])

    async def failing_send(*_args: Any) -> str:
        raise OutboundError("sendmail exited with 1: relaying denied")

    monkeypatch.setattr(outbound, "send_notification", failing_send)
    result = run_cli.invoke(cli_app, ["notify", "test", "alice@example.org"])
    assert result.exit_code == 1
    assert "relaying denied" in result.output


@pytest.mark.parametrize(
    "command",
    [
        "create-admin",
        "db-upgrade",
        "upgrade",
        "policy-sync",
        "geoip-update",
        "quarantine-retention",
        "digest-frequency",
        "seed-demo",
    ],
)
def test_lifecycle_commands_keep_their_help(command: str) -> None:
    result = CliRunner().invoke(cli_app, [command, "--help"])
    assert result.exit_code == 0, result.output
    assert command in result.output


def test_root_help_lists_command_groups() -> None:
    result = CliRunner().invoke(cli_app, ["--help"])
    assert result.exit_code == 0, result.output
    for group in (
        "queue",
        "messages",
        "ingestion",
        "lists",
        "policies",
        "domains",
        "users",
        "nodes",
        "stats",
        "audit",
        "transport",
        "symbols",
        "learn",
        "notify",
        "tokens",
        "login",
        "status",
    ):
        assert group in result.output
