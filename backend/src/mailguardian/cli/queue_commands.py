"""Postfix queue operations (GLOSSARY: Dashboard, Queue).

Without ``--node`` these act on the primary's own queue (the instant
path). With ``--node`` they work from the node's heartbeat snapshot
and dispatch (#240): actions become node commands the target's poll
claims and answers.
"""

from urllib.parse import quote

import typer

from mailguardian.cli import output
from mailguardian.cli.client import handle_errors, open_client
from mailguardian.cli.resolvers import resolve_node

queue_app = typer.Typer(help="Inspect and act on the Postfix mail queue")


@queue_app.command("list")
@handle_errors
def list_queue(
    node: str = typer.Option(
        None, "--node", help="A fleet node's hostname or UUID (default: this host)"
    ),
) -> None:
    """List the Postfix mail queue."""
    with open_client() as client:
        if node is None:
            page = client.get("/dashboard/queue")
            snapshot_note = ""
        else:
            found = resolve_node(client, node)
            page = client.get(f"/nodes/{found['uuid']}/queue")
            snapshot_note = (
                f" — {page.get('depth', 0)} entries as of "
                f"{page.get('as_of') or 'never'}"
            )
    title = "Postfix queue" if node is None else f"Postfix queue on {node}"
    if not page["available"]:
        output.print_table(
            title,
            ["Queue ID", "Queue", "Arrival", "Size", "Sender", "Recipients"],
            [],
            json_data=page,
            empty=(
                "Postfix queue is unavailable on this host."
                if node is None
                else f"{node} has not reported a queue yet."
            ),
        )
        return
    entries = page.get("items", page.get("entries", []))
    output.print_table(
        title + snapshot_note,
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
            for entry in entries
        ],
        json_data=page,
        empty="The Postfix queue is empty.",
    )


def _queue_action(queue_id: str, action: str, node: str | None) -> None:
    if node is None:
        with open_client() as client:
            result = client.post(f"/dashboard/queue/{quote(queue_id, safe='')}/{action}")
        output.emit_result(
            result,
            f"Queue entry {result['queue_id']}: {result['action']} succeeded."
            + (f"\n{result['output']}" if result.get("output") else ""),
        )
        return
    # Dispatched (#240): the node's poll claims the command and records
    # the outcome on the row — check it with `mgctl nodes show`.
    with open_client() as client:
        found = resolve_node(client, node)
        command = client.post(
            f"/nodes/{found['uuid']}/queue/{quote(queue_id, safe='')}/{action}"
        )
    output.emit_result(
        command,
        f"Dispatched queue {action} for {queue_id} to {found['hostname']} "
        f"(command {command['uuid']}, now {command['status']}).",
    )


@queue_app.command("delete")
@handle_errors
def delete_queue_entry(
    queue_id: str = typer.Argument(..., help="Postfix queue id"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
    node: str = typer.Option(
        None, "--node", help="A fleet node's hostname or UUID (default: this host)"
    ),
) -> None:
    """Delete one message from the Postfix queue."""
    output.confirm(f"Delete queue entry {queue_id}?", yes)
    _queue_action(queue_id, "delete", node)


@queue_app.command("hold")
@handle_errors
def hold_queue_entry(
    queue_id: str = typer.Argument(..., help="Postfix queue id"),
    node: str = typer.Option(
        None, "--node", help="A fleet node's hostname or UUID (default: this host)"
    ),
) -> None:
    """Place one queued message on hold."""
    _queue_action(queue_id, "hold", node)


@queue_app.command("release")
@handle_errors
def release_queue_entry(
    queue_id: str = typer.Argument(..., help="Postfix queue id"),
    node: str = typer.Option(
        None, "--node", help="A fleet node's hostname or UUID (default: this host)"
    ),
) -> None:
    """Release one held queued message."""
    _queue_action(queue_id, "release", node)


@queue_app.command("requeue")
@handle_errors
def requeue_queue_entry(
    queue_id: str = typer.Argument(..., help="Postfix queue id"),
    node: str = typer.Option(
        None, "--node", help="A fleet node's hostname or UUID (default: this host)"
    ),
) -> None:
    """Requeue one message for another delivery attempt."""
    _queue_action(queue_id, "requeue", node)
