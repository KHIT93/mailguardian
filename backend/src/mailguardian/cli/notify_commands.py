"""Notification transport commands: discovery and the test send (#262)."""

import typer

from mailguardian.cli import output
from mailguardian.cli.client import handle_errors, open_client

notify_app = typer.Typer(help="Inspect and test outbound notification transports")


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
