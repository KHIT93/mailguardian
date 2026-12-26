"""Scheduler and log-ingestion controls."""

import json

import typer

from mailguardian.cli import output
from mailguardian.cli.client import ApiError, handle_errors, open_client
from mailguardian.cli.resolvers import resolve_task

ingestion_app = typer.Typer(help="Inspect and control scheduler and log-ingestion tasks")


@ingestion_app.command("list")
@handle_errors
def list_tasks() -> None:
    """List scheduled tasks with their last outcome."""
    with open_client() as client:
        tasks = client.get("/scheduler")
    output.print_table(
        "Scheduler tasks",
        ["UUID", "Name", "Enabled", "Interval", "Next run", "Last status", "Payload"],
        [
            (
                task["uuid"],
                task["name"],
                "yes" if task["enabled"] else "no",
                f"{task['interval_seconds']}s",
                task["next_run_at"],
                task["last_status"] or "—",
                output.short_json(task["payload"]),
            )
            for task in tasks
        ],
        json_data=tasks,
        empty="No scheduled tasks.",
    )


@ingestion_app.command("show")
@handle_errors
def show_task(task: str = typer.Argument(..., help="Task name or UUID")) -> None:
    """Show one task including its full payload and last error."""
    with open_client() as client:
        data = resolve_task(client, task)
    output.print_key_values(
        f"Task {data['name']}",
        [
            ("UUID", data["uuid"]),
            ("Enabled", "yes" if data["enabled"] else "no"),
            ("Interval", f"{data['interval_seconds']}s"),
            ("Next run", data["next_run_at"]),
            ("Last run", data["last_run_at"] or "—"),
            ("Last status", data["last_status"] or "—"),
            ("Last error", data["last_error"] or "—"),
            ("Payload", json.dumps(data["payload"])),
        ],
        json_data=data,
    )


@ingestion_app.command("create")
@handle_errors
def create_task(
    name: str = typer.Option(..., "--name", help="Registered handler name"),
    interval: int = typer.Option(..., "--interval", min=30, help="Interval in seconds"),
    payload: str | None = typer.Option(
        None, "--payload", help="JSON object payload"
    ),
) -> None:
    """Schedule a registered handler."""
    parsed: dict = {}
    if payload is not None:
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ApiError(f"Invalid JSON payload: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ApiError("Payload must be a JSON object")
    with open_client() as client:
        task = client.post(
            "/scheduler",
            json_body={
                "name": name,
                "interval_seconds": interval,
                "payload": parsed,
            },
        )
    output.emit_result(
        task,
        f"Scheduled task '{task['name']}' ({task['uuid']}) every {task['interval_seconds']}s.",
    )


@ingestion_app.command("run")
@handle_errors
def run_task(task: str = typer.Argument(..., help="Task name or UUID")) -> None:
    """Mark a task due now; the runner executes it on its next tick."""
    with open_client() as client:
        found = resolve_task(client, task)
        result = client.post(f"/scheduler/{found['uuid']}/run")
    output.emit_result(
        result,
        f"Task '{found['name']}' is due now; the runner will pick it up on its next tick.",
    )


@ingestion_app.command("enable")
@handle_errors
def enable_task(task: str = typer.Argument(..., help="Task name or UUID")) -> None:
    """Enable a scheduled task."""
    with open_client() as client:
        found = resolve_task(client, task)
        updated = client.patch(
            f"/scheduler/{found['uuid']}", json_body={"enabled": True}
        )
    output.emit_result(
        updated, f"Enabled task '{updated['name']}'."
    )


@ingestion_app.command("disable")
@handle_errors
def disable_task(task: str = typer.Argument(..., help="Task name or UUID")) -> None:
    """Disable a scheduled task."""
    with open_client() as client:
        found = resolve_task(client, task)
        updated = client.patch(
            f"/scheduler/{found['uuid']}", json_body={"enabled": False}
        )
    output.emit_result(
        updated, f"Disabled task '{updated['name']}'."
    )


@ingestion_app.command("interval")
@handle_errors
def set_interval(
    task: str = typer.Argument(..., help="Task name or UUID"),
    seconds: int = typer.Argument(..., min=30, help="New interval in seconds"),
) -> None:
    """Change a task's run interval."""
    with open_client() as client:
        found = resolve_task(client, task)
        updated = client.patch(
            f"/scheduler/{found['uuid']}",
            json_body={"interval_seconds": seconds},
        )
    output.emit_result(
        updated,
        f"Task '{updated['name']}' now runs every {updated['interval_seconds']}s.",
    )


@ingestion_app.command("offset")
@handle_errors
def set_offset(
    task: str = typer.Argument(..., help="Log-ingestion task name or UUID"),
    offset: int = typer.Argument(..., min=0, help="New byte offset in the log file"),
) -> None:
    """Rewind or advance a log-ingestion task's file offset (backfill/replay)."""
    with open_client() as client:
        found = resolve_task(client, task)
        updated = client.put(
            f"/scheduler/{found['uuid']}/offset", json_body={"offset": offset}
        )
    output.emit_result(
        updated,
        f"Task '{updated['name']}' offset set to {updated['payload'].get('offset')}; "
        "the task is due now.",
    )
