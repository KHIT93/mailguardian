"""Postfix queue operations (GLOSSARY: Dashboard, Queue)."""

from urllib.parse import quote

import typer

from mailguardian.cli import output
from mailguardian.cli.client import handle_errors, open_client

queue_app = typer.Typer(help="Inspect and act on the Postfix mail queue")


@queue_app.command("list")
@handle_errors
def list_queue() -> None:
    """List the Postfix mail queue."""
    with open_client() as client:
        page = client.get("/dashboard/queue")
    if not page["available"]:
        output.print_table(
            "Postfix queue",
            ["Queue ID", "Queue", "Arrival", "Size", "Sender", "Recipients"],
            [],
            json_data=page,
            empty="Postfix queue is unavailable on this host.",
        )
        return
    output.print_table(
        "Postfix queue",
        ["Queue ID", "Queue", "Arrival", "Size", "Sender", "Recipients"],
        [
            (
                entry["queue_id"],
                entry["queue_name"],
                entry["arrival_time"],
                entry["message_size"],
                entry["sender"],
                ", ".join(
                    f"{r['address']} ({r['delay_reason']})"
                    if r.get("delay_reason")
                    else r["address"]
                    for r in entry["recipients"]
                ),
            )
            for entry in page["items"]
        ],
        json_data=page,
        empty="The Postfix queue is empty.",
    )


def _queue_action(queue_id: str, action: str) -> None:
    with open_client() as client:
        result = client.post(f"/dashboard/queue/{quote(queue_id, safe='')}/{action}")
    output.emit_result(
        result,
        f"Queue entry {result['queue_id']}: {result['action']} succeeded."
        + (f"\n{result['output']}" if result.get("output") else ""),
    )


@queue_app.command("delete")
@handle_errors
def delete_queue_entry(
    queue_id: str = typer.Argument(..., help="Postfix queue id"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Delete one message from the Postfix queue."""
    output.confirm(f"Delete queue entry {queue_id}?", yes)
    _queue_action(queue_id, "delete")


@queue_app.command("hold")
@handle_errors
def hold_queue_entry(queue_id: str = typer.Argument(..., help="Postfix queue id")) -> None:
    """Place one queued message on hold."""
    _queue_action(queue_id, "hold")


@queue_app.command("release")
@handle_errors
def release_queue_entry(
    queue_id: str = typer.Argument(..., help="Postfix queue id"),
) -> None:
    """Release one held queued message."""
    _queue_action(queue_id, "release")


@queue_app.command("requeue")
@handle_errors
def requeue_queue_entry(
    queue_id: str = typer.Argument(..., help="Postfix queue id"),
) -> None:
    """Requeue one message for another delivery attempt."""
    _queue_action(queue_id, "requeue")
