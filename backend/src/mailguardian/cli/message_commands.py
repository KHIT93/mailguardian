"""Message and quarantine browsing, release, learn and resend."""

from pathlib import Path
from typing import Literal

import typer

from mailguardian.cli import output
from mailguardian.cli.client import handle_errors, open_client
from mailguardian.cli.resolvers import resolve_domain

messages_app = typer.Typer(
    help="Browse messages, act on quarantine, learn spam/ham and resend"
)


@messages_app.command("list")
@handle_errors
def list_messages(
    verdict: str | None = typer.Option(None, "--verdict", help="Filter by Verdict"),
    domain: str | None = typer.Option(
        None, "--domain", help="Domain name or UUID"
    ),
    search: str | None = typer.Option(None, "--search", help="Sender/subject/recipient/queue id"),
    received_from: str | None = typer.Option(None, "--received-from", help="ISO timestamp lower bound"),
    received_to: str | None = typer.Option(None, "--received-to", help="ISO timestamp upper bound"),
    released: bool | None = typer.Option(
        None, "--released/--not-released", help="Filter by release state"
    ),
    sort: Literal["received_at", "score"] = typer.Option(
        "received_at", "--sort", help="Sort column"
    ),
    order: Literal["asc", "desc"] = typer.Option("desc", "--order", help="Sort direction"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    offset: int = typer.Option(0, "--offset", min=0),
) -> None:
    """List messages, newest first by default."""
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain) if domain else None
        page = client.get(
            "/messages",
            params={
                "verdict": verdict,
                "domain_uuid": domain_uuid,
                "search": search,
                "received_from": received_from,
                "received_to": received_to,
                "released": released,
                "sort": sort,
                "order": order,
                "limit": limit,
                "offset": offset,
            },
        )
    output.print_table(
        f"Messages ({page['total']} total)",
        ["UUID", "Received", "Verdict", "Score", "Sender", "Subject"],
        [
            (
                item["uuid"],
                item["received_at"],
                item["verdict"] or "—",
                item["score"] if item["score"] is not None else "—",
                item["sender"] or "(empty)",
                item["subject"] or "(no subject)",
            )
            for item in page["items"]
        ],
        json_data=page,
        empty="No messages matched.",
    )


@messages_app.command("show")
@handle_errors
def show_message(
    message_uuid: str = typer.Argument(..., help="Message UUID"),
) -> None:
    """Show one message with its headers, signals, scan report and transport log."""
    with open_client() as client:
        detail = client.get(f"/messages/{message_uuid}")
    message = detail["message"]
    output.print_key_values(
        f"Message {message['uuid']}",
        [
            ("Received", message["received_at"]),
            ("Sender", message["sender"] or "(empty)"),
            ("Recipients", ", ".join(message["recipients"])),
            ("Subject", message["subject"] or "(no subject)"),
            ("Verdict", message["verdict"] or "—"),
            ("Rspamd verdict", message["rspamd_verdict"] or "—"),
            ("Score", message["score"]),
            ("Signal weight", message["signal_weight"]),
            ("Learned", message["learned"] or "—"),
            ("Released", message["released_at"] or "—"),
            ("Queue id", message["postfix_queue_id"] or "—"),
            ("Client", f"{message['client_ip'] or '—'} {message['client_hostname'] or ''}".strip()),
            ("Country", message["client_country"] or "—"),
            ("Stored EML", "yes" if message["stored"] else "no"),
        ],
        json_data=detail,
    )
    if output.is_json():
        return
    if detail["signals"]:
        output.print_table(
            "Signals",
            ["Signal", "Fired", "Weight", "Explanation"],
            [
                (
                    signal["name"],
                    "yes" if signal["fired"] else "no",
                    signal["score_contribution"],
                    signal["explanation"] or "—",
                )
                for signal in detail["signals"]
            ],
        )
    if detail["scan_reports"]:
        output.print_table(
            "Scan report",
            ["Symbol", "Score", "Engine", "Description"],
            [
                (
                    report["symbol"],
                    report["score"],
                    report["engine"],
                    report["description"] or "—",
                )
                for report in detail["scan_reports"]
            ],
        )
    if detail["rbl_reports"]:
        output.print_table(
            "RBL reports",
            ["RBL", "Client IP", "Listed", "Response"],
            [
                (
                    report["name"],
                    report["client_ip"] or "—",
                    "yes" if report["listed"] else "no",
                    report["response"] or "—",
                )
                for report in detail["rbl_reports"]
            ],
        )
    if detail["transport_log"]:
        output.print_table(
            "Transport log",
            ["Occurred", "Event", "Queue id", "Detail"],
            [
                (
                    entry["occurred_at"],
                    entry["event"],
                    entry["postfix_queue_id"] or "—",
                    entry["detail"] or "—",
                )
                for entry in detail["transport_log"]
            ],
        )
    if detail["headers"]:
        output.print_table(
            "Headers",
            ["#", "Name", "Value"],
            [
                (header["position"], header["name"], header["value"])
                for header in detail["headers"]
            ],
        )


@messages_app.command("download")
@handle_errors
def download_message(
    message_uuid: str = typer.Argument(..., help="Message UUID"),
    output_path: Path | None = typer.Option(
        None, "--output", "-o", help="Where to write the EML (default: <uuid>.eml)"
    ),
) -> None:
    """Download a stored message as a raw EML file."""
    destination = output_path or Path(f"{message_uuid}.eml")
    with open_client() as client:
        content = client.download(f"/messages/{message_uuid}/download")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    output.emit_result(
        {"uuid": message_uuid, "path": str(destination), "bytes": len(content)},
        f"Wrote {len(content)} bytes to {destination}",
    )


@messages_app.command("preview")
@handle_errors
def preview_message(
    message_uuid: str = typer.Argument(..., help="Message UUID"),
    html: bool = typer.Option(False, "--html", help="Print the sanitized HTML part"),
) -> None:
    """Print the sanitized text (or HTML) preview of a stored message."""
    with open_client() as client:
        preview = client.get(f"/messages/{message_uuid}/preview")
    if output.is_json():
        output.emit_json(preview)
        return
    body = preview.get("html") if html else preview.get("text")
    if body is None:
        body = preview.get("text") if html else preview.get("html")
    if body is None:
        typer.echo("No preview parts available.")
        return
    typer.echo(body)


def _message_action(message_uuid: str, action: str, done: str) -> None:
    with open_client() as client:
        result = client.post(f"/messages/{message_uuid}/{action}")
    output.emit_result(result, f"{done} message {message_uuid}.")


@messages_app.command("release")
@handle_errors
def release_message(
    message_uuid: str = typer.Argument(..., help="Message UUID"),
) -> None:
    """Release a quarantined message: re-scan, then deliver."""
    _message_action(message_uuid, "release", "Released")


@messages_app.command("mark-spam")
@handle_errors
def mark_spam(
    message_uuid: str = typer.Argument(..., help="Message UUID"),
) -> None:
    """Teach Rspamd and the Signal Engine that this message is spam."""
    _message_action(message_uuid, "mark-spam", "Marked spam")


@messages_app.command("mark-ham")
@handle_errors
def mark_ham(
    message_uuid: str = typer.Argument(..., help="Message UUID"),
) -> None:
    """Teach Rspamd and the Signal Engine that this message is ham."""
    _message_action(message_uuid, "mark-ham", "Marked ham")


@messages_app.command("resend")
@handle_errors
def resend_message(
    message_uuid: str = typer.Argument(..., help="Message UUID"),
) -> None:
    """Resend a stored message without re-scanning it."""
    _message_action(message_uuid, "resend", "Resent")


@messages_app.command("delete")
@handle_errors
def delete_messages(
    uuids: list[str] = typer.Argument(..., help="One or more message UUIDs"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Delete messages with their records and stored EML files."""
    output.confirm(
        f"Delete {len(uuids)} message(s) and their stored EML files?", yes
    )
    with open_client() as client:
        result = client.post("/messages/bulk-delete", json_body={"uuids": uuids})
    output.emit_result(
        result,
        f"Deleted {len(result['deleted'])} message(s); "
        f"{len(result['missing'])} missing (or outside your scope).",
    )
