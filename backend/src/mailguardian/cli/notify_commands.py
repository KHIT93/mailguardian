"""Notification commands: the catalogue, transport discovery, the test
send and the delivery log (#261, #262, #264)."""

from typing import Any

import typer

from mailguardian.cli import output
from mailguardian.cli.client import handle_errors, open_client

notify_app = typer.Typer(help="Inspect notifications and test delivery")


@notify_app.command("classes")
@handle_errors
def classes() -> None:
    """List the notification catalogue and every class's policy state."""
    with open_client() as client:
        data = client.get("/notifications/classes")
    output.print_table(
        "Notification catalogue",
        ["Class", "Policy", "Enabled", "Setting"],
        [
            (
                item["key"],
                # A planned class keeps its toggle but has no producer
                # yet — starred here, spelled out in the footnote below.
                item["policy"] + ("" if item["status"] == "active" else "*"),
                "yes" if item["enabled"] else "no",
                item.get("setting") or "—",
            )
            for item in data
        ],
        json_data=data,
    )
    if any(item["status"] == "planned" for item in data):
        output.message(
            "[dim]* planned — the toggle exists but nothing sends until the "
            "producer lands (#240, #265–#269).[/dim]"
        )


@notify_app.command("log")
@handle_errors
def log(
    notification_class: str = typer.Option(
        None, "--class", help="Filter by catalogue class key"
    ),
    recipient: str = typer.Option(None, "--recipient", help="Filter by recipient"),
    status: str = typer.Option(
        None,
        "--status",
        help="Filter by status: pending, sent, failed, superseded",
    ),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    offset: int = typer.Option(0, "--offset", min=0),
) -> None:
    """Browse the notification delivery log, newest first."""
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if notification_class is not None:
        params["notification_class"] = notification_class
    if recipient is not None:
        params["recipient"] = recipient
    if status is not None:
        params["attempt_status"] = status
    with open_client() as client:
        data = client.get("/notifications/log", params=params)

    def _when(item: dict[str, Any]) -> str:
        # The moment that matters for the status: sent, next retry, or
        # queued. Short form; full timestamps ride in --json.
        stamp = item.get("sent_at") or item.get("next_attempt_at") or item["created_at"]
        return stamp[5:16].replace("T", " ")

    # Subject rides in --json and the console page; five columns keep
    # the table inside a standard terminal.
    output.print_table(
        "Notification delivery log",
        ["Class", "Recipient", "Status", "When", "Error"],
        [
            (
                item["notification_class"],
                item["recipient"],
                item["status"],
                _when(item),
                item.get("last_error") or "—",
            )
            for item in data
        ],
        json_data=data,
        empty="No notifications match the filters.",
    )


@notify_app.command("transports")
@handle_errors
def transports() -> None:
    """List every outbound transport and whether it can be selected."""
    with open_client() as client:
        data = client.get("/notifications/transports")
    output.print_table(
        "Outbound transports",
        ["Transport", "Available", "Reason"],
        [
            (
                item["name"],
                "yes" if item["available"] else "no",
                item.get("reason") or "—",
            )
            for item in data
        ],
        json_data=data,
    )


@notify_app.command("test")
@handle_errors
def test(
    recipient: str = typer.Argument(..., help="Address the test mail goes to"),
    subject: str = typer.Option(
        None, "--subject", help="Override the test subject"
    ),
    text: str = typer.Option(
        None, "--text", help="Override the test body"
    ),
) -> None:
    """Send one test notification through the configured transport."""
    body: dict[str, str] = {"recipient": recipient}
    if subject is not None:
        body["subject"] = subject
    if text is not None:
        body["text"] = text
    with open_client() as client:
        data = client.post("/notifications/test", json_body=body)
    output.emit_result(
        data,
        f"Test notification sent to {data['recipient']} via {data['transport']}.",
    )
