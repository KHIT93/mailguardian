"""Fleet layer tests (#240): roles, heartbeat, dispatch, offline watch.

The database is the bus — these tests exercise it as one: a node's
heartbeat lands on its row, the primary's fleet watch reads the stamp
and raises the staged node.offline notice (#261), and dispatched
commands are claimed and answered through the host-command seam the
Dashboard already owns (#232).
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import Settings
from mailguardian.models import (
    Node,
    NodeCommand,
    NotificationAttempt,
    SchedulerTask,
)
from mailguardian.models.node_command import STATUS_PENDING
from mailguardian.scheduler import (
    ensure_builtin_tasks,
    ensure_task,
    register,
    run_due_tasks,
)
from mailguardian.services import fleet, system
from mailguardian.services.system import CommandResult
from mailguardian.utils import utcnow

RunDb = Callable[[Callable[[AsyncSession], Awaitable[Any]]], Any]

POSTQUEUE_OUTPUT = "\n".join(
    [
        '{"queue_name":"deferred","queue_id":"3F2A1B9C4D5E","arrival_time":1766000000.5,'
        '"message_size":2048,"sender":"spammer@example.net",'
        '"recipients":[{"address":"victim@example.org","delay_reason":"connection refused"}]}',
        '{"queue_name":"hold","queue_id":"9Z8Y7X!","arrival_time":1766000100.0,'
        '"message_size":128,"sender":"bounce@example.org",'
        '"recipients":[{"address":"gone@example.net","delay_reason":null}]}',
    ]
)


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "notify_from": "MailGuardian <mailguardian@example.org>",
        "notify_admin_recipients": ["admins@example.org"],
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


async def seed_node(
    session: AsyncSession,
    *,
    hostname: str = "mx2.example.org",
    kind: str = "agent",
    enabled: bool = True,
    last_seen_at: Any = None,
    offline: bool = False,
) -> Node:
    node = Node(
        hostname=hostname,
        kind=kind,
        enabled=enabled,
        last_seen_at=last_seen_at,
        offline=offline,
    )
    session.add(node)
    await session.flush()
    return node


def get_node(run_db: RunDb, hostname: str) -> Node:
    async def _one(session: AsyncSession) -> Node:
        row = (
            await session.exec(select(Node).where(Node.hostname == hostname))
        ).first()
        assert row is not None
        return row

    return run_db(_one)


def attempts(run_db: RunDb) -> list[NotificationAttempt]:
    async def _all(session: AsyncSession) -> list[NotificationAttempt]:
        return list((await session.exec(select(NotificationAttempt))).all())

    return run_db(_all)


class FakeController:
    """Stand-in Rspamd controller: up, with a version."""

    async def ping(self) -> bool:
        return True

    async def stat(self) -> Any:
        from mailguardian.services.rspamd import RspamdStat

        return RspamdStat(version="3.10.0")


class FakeRedisUp:
    """Stand-in Redis: up, with a version."""

    async def ping(self) -> bool:
        return True

    async def info(self, section: str = "server") -> dict[str, str]:
        return {"redis_version": "8.2.0"}


def _queue_output(count: int) -> str:
    return "\n".join(
        f'{{"queue_name":"deferred","queue_id":"Q{index:03d}","arrival_time":1766000000.0,'
        f'"message_size":1,"sender":"s@example.net","recipients":[]}}'
        for index in range(count)
    )


@pytest.fixture
def host_commands(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[list[str]]]:
    """Stub the host-command seam; record every invocation."""
    calls: dict[str, list[list[str]]] = {}

    async def fake_run_command(
        args: list[str], *, _timeout: float = 5.0
    ) -> CommandResult | None:
        calls.setdefault(" ".join(args[:2]), []).append(args)
        if args[0].endswith("postqueue"):
            return CommandResult(code=0, output=POSTQUEUE_OUTPUT)
        if args[:2] == ["systemctl", "is-active"]:
            return CommandResult(code=0, output="active")
        if args[0] == "postconf":
            return CommandResult(code=0, output="3.9.0")
        if args[0] == "clamscan":
            return CommandResult(code=0, output="ClamAV 1.4.0")
        if args[0].endswith("postsuper"):
            return CommandResult(code=0, output=f"postsuper: {args[-1]} ok")
        return None

    monkeypatch.setattr(system, "run_command", fake_run_command)
    return calls


@pytest.fixture
def melting_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    """A queue deeper than the report cap."""

    async def fake_run_command(
        args: list[str], *, _timeout: float = 5.0
    ) -> CommandResult | None:
        if args[0].endswith("postqueue"):
            return CommandResult(
                code=0, output=_queue_output(fleet.QUEUE_ENTRY_CAP + 25)
            )
        if args[:2] == ["systemctl", "is-active"]:
            return CommandResult(code=0, output="active")
        return None

    monkeypatch.setattr(system, "run_command", fake_run_command)


# --- Membership: the deliberate act -----------------------------------------


def test_primary_upserts_its_own_row(run_db: RunDb) -> None:
    settings = make_settings(node_role="primary", node_name="mx1.example.org")

    async def _seed_and_resolve(session: AsyncSession) -> tuple[int, int]:
        first = await fleet.ensure_own_node(session, settings)
        second = await fleet.ensure_own_node(session, settings)
        return first.id, second.id

    first_id, second_id = run_db(_seed_and_resolve)
    assert first_id == second_id
    assert get_node(run_db, "mx1.example.org").kind == "primary"


def test_agent_refuses_to_run_unregistered(run_db: RunDb) -> None:
    settings = make_settings(node_role="agent", node_name="ghost.example.org")

    async def _resolve(session: AsyncSession) -> None:
        await fleet.ensure_own_node(session, settings)

    with pytest.raises(fleet.NodeRegistrationError, match="mgctl nodes create"):
        run_db(_resolve)


def test_agent_refuses_to_run_disabled(run_db: RunDb) -> None:
    settings = make_settings(node_role="agent", node_name="mx2.example.org")

    async def _seed(session: AsyncSession) -> None:
        await seed_node(session, enabled=False)

    run_db(_seed)

    async def _resolve(session: AsyncSession) -> None:
        await fleet.ensure_own_node(session, settings)

    with pytest.raises(fleet.NodeRegistrationError, match="disabled"):
        run_db(_resolve)


def test_agent_resolves_its_registered_row(run_db: RunDb) -> None:
    settings = make_settings(node_role="agent", node_name="mx2.example.org")

    async def _seed_and_resolve(session: AsyncSession) -> bool:
        seeded = await seed_node(session)
        own = await fleet.ensure_own_node(session, settings)
        return own.id == seeded.id

    assert run_db(_seed_and_resolve) is True


# --- Heartbeat: the node's own snapshot --------------------------------------


@pytest.mark.usefixtures("host_commands")
def test_heartbeat_writes_the_snapshot(run_db: RunDb) -> None:
    settings = make_settings(node_role="agent", node_name="mx2.example.org")

    async def _seed_and_beat(session: AsyncSession) -> dict[str, Any]:
        await seed_node(session)
        return await fleet.heartbeat(
            session, settings, rspamd=FakeController(), redis=FakeRedisUp()
        )

    summary = run_db(_seed_and_beat)
    node = get_node(run_db, "mx2.example.org")

    assert node.last_seen_at is not None
    assert node.version is not None
    assert summary["queue_depth"] == 2

    report = node.last_report
    assert report["services"]["rspamd"]["up"] is True
    assert report["services"]["rspamd"]["version"] == "3.10.0"
    assert report["services"]["postfix"]["up"] is True
    assert report["services"]["redis"]["up"] is True
    assert report["queue"]["depth"] == 2
    assert report["queue"]["entries"][0]["queue_id"] == "3F2A1B9C4D5E"
    assert report["disk_percent"] >= 0
    assert set(report["load"]) == {"1", "5", "15"}


@pytest.mark.usefixtures("melting_queue")
def test_heartbeat_caps_the_queue_entries(run_db: RunDb) -> None:
    settings = make_settings(node_role="agent", node_name="mx2.example.org")

    async def _seed_and_beat(session: AsyncSession) -> dict[str, Any]:
        await seed_node(session)
        return await fleet.heartbeat(session, settings, rspamd=None, redis=None)

    run_db(_seed_and_beat)
    report = get_node(run_db, "mx2.example.org").last_report
    assert report["queue"]["depth"] == fleet.QUEUE_ENTRY_CAP + 25
    assert len(report["queue"]["entries"]) == fleet.QUEUE_ENTRY_CAP


@pytest.mark.usefixtures("host_commands")
def test_heartbeat_answers_on_a_fresh_install(run_db: RunDb, tmp_path: Path) -> None:
    """A fresh node has stored no mail yet — the message store does not
    exist, and the heartbeat still reports: the disk probe creates the
    directory instead of crashing the report around it. (Found by CI,
    where the checkout has no var/messages.)"""
    settings = make_settings(
        node_role="agent",
        node_name="mx2.example.org",
        message_store_dir=str(tmp_path / "fresh" / "messages"),
    )
    assert not (tmp_path / "fresh").exists()

    async def _seed_and_beat(session: AsyncSession) -> dict[str, Any]:
        await seed_node(session)
        return await fleet.heartbeat(session, settings, rspamd=None, redis=None)

    run_db(_seed_and_beat)
    report = get_node(run_db, "mx2.example.org").last_report
    assert "disk_percent" in report
    assert (tmp_path / "fresh" / "messages").is_dir()


# --- Dispatch: claim, run, answer -------------------------------------------


def test_poll_commands_runs_queue_actions(run_db: RunDb, host_commands: dict) -> None:
    settings = make_settings(node_role="agent", node_name="mx2.example.org")

    async def _seed(session: AsyncSession) -> None:
        node = await seed_node(session)
        session.add(
            NodeCommand(
                node_id=node.id,
                command="queue.hold",
                payload={"queue_id": "3F2A1B9C4D5E"},
            )
        )

    run_db(_seed)

    async def _poll(session: AsyncSession) -> dict[str, Any]:
        return await fleet.poll_commands(session, settings)

    assert run_db(_poll) == {"executed": 1, "failed": 0}

    postsuper_calls = [
        calls for key, calls in host_commands.items() if "postsuper" in key
    ]
    assert postsuper_calls, "postsuper was never invoked"
    assert postsuper_calls[0][0][-1] == "3F2A1B9C4D5E"

    async def _command(session: AsyncSession) -> NodeCommand:
        row = (await session.exec(select(NodeCommand))).first()
        assert row is not None
        return row

    row = run_db(_command)
    assert row.status == "done"
    assert row.claimed_at is not None
    assert row.finished_at is not None


@pytest.mark.usefixtures("host_commands")
def test_poll_commands_records_failures_and_unknown_commands(
    run_db: RunDb,
) -> None:
    settings = make_settings(node_role="agent", node_name="mx2.example.org")

    async def _seed(session: AsyncSession) -> None:
        node = await seed_node(session)
        session.add(
            NodeCommand(
                node_id=node.id, command="queue.hold", payload={"queue_id": "B*A D"}
            )
        )
        session.add(NodeCommand(node_id=node.id, command="reboot.now", payload={}))

    run_db(_seed)

    async def _poll(session: AsyncSession) -> dict[str, Any]:
        return await fleet.poll_commands(session, settings)

    assert run_db(_poll) == {"executed": 0, "failed": 2}

    async def _commands(session: AsyncSession) -> dict[str, NodeCommand]:
        rows = list((await session.exec(select(NodeCommand))).all())
        return {row.command: row for row in rows}

    rows = run_db(_commands)
    assert rows["queue.hold"].status == "error"
    assert "Malformed queue command" in (rows["queue.hold"].error or "")
    assert rows["reboot.now"].status == "error"
    assert "Unknown command" in (rows["reboot.now"].error or "")


@pytest.mark.usefixtures("host_commands")
def test_poll_commands_runs_policy_sync(
    run_db: RunDb, fake_redis: Any
) -> None:
    settings = make_settings(node_role="agent", node_name="mx2.example.org")

    async def _seed(session: AsyncSession) -> None:
        node = await seed_node(session)
        session.add(NodeCommand(node_id=node.id, command="policy.sync", payload={}))

    run_db(_seed)

    async def _poll(session: AsyncSession) -> dict[str, Any]:
        return await fleet.poll_commands(session, settings, redis=fake_redis)

    assert run_db(_poll) == {"executed": 1, "failed": 0}

    async def _command(session: AsyncSession) -> NodeCommand:
        row = (await session.exec(select(NodeCommand))).first()
        assert row is not None
        return row

    row = run_db(_command)
    assert row.status == "done"
    assert "re-rendered" in (row.result or "")


def test_poll_commands_only_claims_its_own_node(
    run_db: RunDb, fake_redis: Any
) -> None:
    settings = make_settings(node_role="agent", node_name="mx2.example.org")

    async def _seed(session: AsyncSession) -> None:
        mine = await seed_node(session, hostname="mx2.example.org")
        other = await seed_node(session, hostname="mx3.example.org")
        session.add(NodeCommand(node_id=mine.id, command="policy.sync"))
        session.add(NodeCommand(node_id=other.id, command="policy.sync"))

    run_db(_seed)

    async def _poll(session: AsyncSession) -> dict[str, Any]:
        return await fleet.poll_commands(session, settings, redis=fake_redis)

    assert run_db(_poll) == {"executed": 1, "failed": 0}

    async def _pending(session: AsyncSession) -> int:
        rows = list(
            (
                await session.exec(
                    select(NodeCommand).where(NodeCommand.status == STATUS_PENDING)
                )
            ).all()
        )
        return len(rows)

    # The other node's command is still waiting for its own poll.
    assert run_db(_pending) == 1


# --- The offline watch -------------------------------------------------------


def test_silent_agent_goes_offline_once(run_db: RunDb) -> None:
    settings = make_settings(node_offline_after_seconds=300)

    async def _seed(session: AsyncSession) -> None:
        await seed_node(session, last_seen_at=utcnow() - timedelta(minutes=10))

    run_db(_seed)

    async def _evaluate(session: AsyncSession) -> dict[str, Any]:
        return await fleet.evaluate_nodes(session, settings)

    assert run_db(_evaluate) == {"offline": ["mx2.example.org"], "recovered": []}
    assert len(attempts(run_db)) == 1
    # The next sweep announces nothing new while the node stays silent.
    assert run_db(_evaluate) == {"offline": [], "recovered": []}
    assert len(attempts(run_db)) == 1

    node = get_node(run_db, "mx2.example.org")
    assert node.offline is True

    notice = attempts(run_db)[0]
    assert notice.notification_class == "node.offline"
    assert notice.dedupe_key == f"node.offline:{node.uuid}"
    assert notice.subject == "MailGuardian: Node mx2.example.org is offline"


def test_a_returning_agent_recovers(run_db: RunDb) -> None:
    settings = make_settings(node_offline_after_seconds=300)

    async def _seed(session: AsyncSession) -> None:
        await seed_node(
            session, last_seen_at=utcnow() - timedelta(minutes=10), offline=True
        )

    run_db(_seed)

    async def _recover(session: AsyncSession) -> dict[str, Any]:
        node = (
            await session.exec(select(Node).where(Node.hostname == "mx2.example.org"))
        ).first()
        assert node is not None
        node.last_seen_at = utcnow()
        session.add(node)
        return await fleet.evaluate_nodes(session, settings)

    assert run_db(_recover) == {"offline": [], "recovered": ["mx2.example.org"]}
    assert get_node(run_db, "mx2.example.org").offline is False

    rows = attempts(run_db)
    assert len(rows) == 1
    assert rows[0].subject == "MailGuardian: Node mx2.example.org is back online"


def test_a_freshly_registered_agent_gets_its_grace(run_db: RunDb) -> None:
    settings = make_settings(node_offline_after_seconds=300)

    async def _seed_and_evaluate(session: AsyncSession) -> dict[str, Any]:
        # Registered moments ago, never heartbeaten: the grace period
        # runs from created_at, so no notice yet.
        await seed_node(session, last_seen_at=None)
        return await fleet.evaluate_nodes(session, settings)

    assert run_db(_seed_and_evaluate) == {"offline": [], "recovered": []}


def test_disabled_and_primary_nodes_are_not_watched(run_db: RunDb) -> None:
    settings = make_settings(node_offline_after_seconds=300)

    async def _seed_and_evaluate(session: AsyncSession) -> dict[str, Any]:
        await seed_node(
            session, enabled=False, last_seen_at=utcnow() - timedelta(hours=3)
        )
        await seed_node(
            session,
            hostname="mx1.example.org",
            kind="primary",
            last_seen_at=utcnow() - timedelta(hours=3),
        )
        return await fleet.evaluate_nodes(session, settings)

    assert run_db(_seed_and_evaluate) == {"offline": [], "recovered": []}
    assert attempts(run_db) == []


def test_node_offline_class_can_be_switched_off(run_db: RunDb) -> None:
    settings = make_settings(
        node_offline_after_seconds=300, notify_node_offline_enabled=False
    )

    async def _seed_and_evaluate(session: AsyncSession) -> dict[str, Any]:
        await seed_node(session, last_seen_at=utcnow() - timedelta(minutes=10))
        return await fleet.evaluate_nodes(session, settings)

    # The state still flips — the console shows it — but no mail.
    assert run_db(_seed_and_evaluate) == {
        "offline": ["mx2.example.org"],
        "recovered": [],
    }
    assert attempts(run_db) == []
    assert get_node(run_db, "mx2.example.org").offline is True


# --- The scheduler claims exactly its own work -------------------------------


def test_run_due_tasks_honours_node_scope(run_db: RunDb) -> None:
    ran: list[str] = []

    @register("fleet.probe.primary")
    async def _probe_primary(_session: AsyncSession, _payload: dict) -> None:
        ran.append("primary")

    @register("fleet.probe.node")
    async def _probe_node(_session: AsyncSession, _payload: dict) -> None:
        ran.append("node")

    async def _seed(session: AsyncSession) -> int:
        agent = await seed_node(session)
        session.add(SchedulerTask(name="fleet.probe.primary", interval_seconds=60))
        session.add(
            SchedulerTask(
                name="fleet.probe.node", interval_seconds=60, node_id=agent.id
            )
        )
        return agent.id

    agent_id = run_db(_seed)

    async def _primary_tick(session: AsyncSession) -> int:
        return await run_due_tasks(session, None)

    async def _agent_tick(session: AsyncSession) -> int:
        return await run_due_tasks(session, agent_id)

    assert run_db(_primary_tick) == 1
    assert ran == ["primary"]
    assert run_db(_agent_tick) == 1
    assert ran == ["primary", "node"]


def test_builtin_tasks_are_scoped_per_role(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> int:
        agent = await seed_node(session)
        await ensure_builtin_tasks(session, None)
        await ensure_builtin_tasks(session, agent.id)
        return agent.id

    agent_id = run_db(_seed)

    async def _names(session: AsyncSession) -> dict[str, list[str]]:
        rows = list((await session.exec(select(SchedulerTask))).all())
        return {
            "primary": sorted(row.name for row in rows if row.node_id is None),
            "agent": sorted(row.name for row in rows if row.node_id == agent_id),
        }

    scoped = run_db(_names)
    # The control plane lives on the primary only.
    assert "fleet.checks" in scoped["primary"]
    assert "notifications.drain" in scoped["primary"]
    assert "fleet.checks" not in scoped["agent"]
    assert "notifications.drain" not in scoped["agent"]
    # Every node runs its own heartbeat and command poll — the pair key
    # makes the same handler two rows, one per runner.
    for name in ("node.heartbeat", "node.dispatch"):
        assert name in scoped["primary"]
        assert name in scoped["agent"]


def test_ensure_task_pairs_are_unique(run_db: RunDb) -> None:
    async def _seed(session: AsyncSession) -> tuple[int, int]:
        first = await ensure_task(session, "node.heartbeat", interval_seconds=60)
        second = await ensure_task(session, "node.heartbeat", interval_seconds=60)
        return first.id, second.id

    first_id, second_id = run_db(_seed)
    assert first_id == second_id
