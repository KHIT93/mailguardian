"""Status and reporting: system status, stats, audit, transport, symbols, learn."""

import typer

from mailguardian.cli import output
from mailguardian.cli.client import handle_errors, open_client
from mailguardian.cli.resolvers import resolve_domain

stats_app = typer.Typer(help="System statistics and report breakdowns")
audit_app = typer.Typer(help="Browse the audit log")
transport_app = typer.Typer(help="Browse the full message processing log")
symbols_app = typer.Typer(help="Inspect Rspamd symbols and metric thresholds")
learn_app = typer.Typer(help="Bayes feedback loop statistics")


def register(root: typer.Typer) -> None:
    """Attach the top-level status command."""

    @root.command("status")
    @handle_errors
    def status() -> None:
        """Show mail-core service health, versions and load."""
        with open_client() as client:
            data = client.get("/dashboard/system")
        output.print_table(
            "Services",
            ["Service", "Up", "Version", "Detail"],
            [
                (
                    service["name"],
                    "yes" if service["up"] is True else "no" if service["up"] is False else "unknown",
                    service.get("version") or "—",
                    service.get("detail") or "—",
                )
                for service in data["services"]
            ],
            json_data=data,
        )
        if not output.is_json():
            load = data["load"]
            output.message(
                f"Load average: 1m {load['1']:.2f}, 5m {load['5']:.2f}, 15m {load['15']:.2f}"
            )


@stats_app.command("summary")
@handle_errors
def stats_summary() -> None:
    """System-wide totals for the dashboard."""
    with open_client() as client:
        data = client.get("/stats/summary")
    output.print_key_values("Stats summary", data.items(), json_data=data)


@stats_app.command("volumes")
@handle_errors
def stats_volumes(days: int = typer.Option(7, "--days", min=1, max=90)) -> None:
    """Daily message volumes split by Verdict."""
    with open_client() as client:
        data = client.get("/stats/volumes", params={"days": days})
    output.print_table(
        "Daily volumes",
        ["Date", "Total", "Deliver", "Quarantine", "Reject", "Add header", "Other"],
        [
            (
                point["date"],
                point["total"],
                point["deliver"],
                point["quarantine"],
                point["reject"],
                point["add_header"],
                point["other"],
            )
            for point in data
        ],
        json_data=data,
        empty="No volumes in this window.",
    )


@stats_app.command("hourly")
@handle_errors
def stats_hourly(hours: int = typer.Option(24, "--hours", min=1, max=168)) -> None:
    """Messages processed per hour."""
    with open_client() as client:
        data = client.get("/stats/hourly", params={"hours": hours})
    output.print_table(
        "Hourly volumes",
        ["Hour (UTC)", "Total"],
        [(point["hour"], point["total"]) for point in data],
        json_data=data,
        empty="No volumes in this window.",
    )


@stats_app.command("verdicts")
@handle_errors
def stats_verdicts(days: int = typer.Option(7, "--days", min=1, max=90)) -> None:
    """Verdict breakdown over a window."""
    with open_client() as client:
        data = client.get("/stats/verdicts", params={"days": days})
    output.print_table(
        "Verdict breakdown",
        ["Verdict", "Count"],
        [(item["verdict"] or "(none)", item["count"]) for item in data],
        json_data=data,
        empty="No verdicts in this window.",
    )


@stats_app.command("domains")
@handle_errors
def stats_domains(days: int = typer.Option(7, "--days", min=1, max=90)) -> None:
    """Per-domain volume and quarantine counts."""
    with open_client() as client:
        data = client.get("/stats/domains", params={"days": days})
    output.print_table(
        "Domain volumes",
        ["Domain", "Total", "Quarantined"],
        [
            (item["domain_name"], item["total"], item["quarantined"])
            for item in data
        ],
        json_data=data,
        empty="No domain activity in this window.",
    )


@stats_app.command("countries")
@handle_errors
def stats_countries(
    days: int = typer.Option(7, "--days", min=1, max=90),
    limit: int = typer.Option(10, "--limit", min=1, max=50),
) -> None:
    """Top sender countries from the local GeoIP database."""
    with open_client() as client:
        data = client.get(
            "/stats/countries", params={"days": days, "limit": limit}
        )
    output.print_table(
        "Sender countries",
        ["Country", "Count"],
        [(item["country"], item["count"]) for item in data],
        json_data=data,
        empty="No GeoIP country data (feature off or no matches).",
    )


@stats_app.command("symbols")
@handle_errors
def stats_symbols(
    days: int = typer.Option(7, "--days", min=1, max=90),
    domain: str | None = typer.Option(None, "--domain", help="Domain name or UUID"),
    limit: int = typer.Option(20, "--limit", min=1, max=100),
) -> None:
    """Which symbols contributed most over a window."""
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain) if domain else None
        data = client.get(
            "/stats/symbols",
            params={"days": days, "domain_uuid": domain_uuid, "limit": limit},
        )
    output.print_table(
        "Symbol breakdown",
        ["Symbol", "Count", "Total score"],
        [
            (item["symbol"], item["count"], item["total_score"])
            for item in data
        ],
        json_data=data,
        empty="No scan symbols in this window.",
    )


@audit_app.command("list")
@handle_errors
def list_audit(
    action: str | None = typer.Option(None, "--action"),
    actor: str | None = typer.Option(None, "--actor", help="Actor user UUID"),
    target_type: str | None = typer.Option(None, "--target-type"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    offset: int = typer.Option(0, "--offset", min=0),
) -> None:
    """Browse the audit log, newest first."""
    with open_client() as client:
        entries = client.get(
            "/audit-log",
            params={
                "action": action,
                "actor_uuid": actor,
                "target_type": target_type,
                "limit": limit,
                "offset": offset,
            },
        )
    output.print_table(
        "Audit log",
        ["Created", "Actor", "Action", "Target", "Target ID", "Detail"],
        [
            (
                entry["created_at"],
                entry["actor_uuid"] or "system",
                entry["action"],
                entry["target_type"] or "—",
                entry["target_id"] or "—",
                output.short_json(entry["detail"]) if entry["detail"] else "—",
            )
            for entry in entries
        ],
        json_data=entries,
        empty="No audit entries matched.",
    )


@transport_app.command("list")
@handle_errors
def list_transport(
    queue_id: str | None = typer.Option(None, "--queue-id"),
    event: str | None = typer.Option(None, "--event"),
    occurred_from: str | None = typer.Option(None, "--from", help="ISO timestamp lower bound"),
    occurred_to: str | None = typer.Option(None, "--to", help="ISO timestamp upper bound"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    offset: int = typer.Option(0, "--offset", min=0),
) -> None:
    """Browse the full processing log, newest first."""
    with open_client() as client:
        page = client.get(
            "/transport-log",
            params={
                "queue_id": queue_id,
                "event": event,
                "occurred_from": occurred_from,
                "occurred_to": occurred_to,
                "limit": limit,
                "offset": offset,
            },
        )
    output.print_table(
        f"Transport log ({page['total']} total)",
        ["Occurred", "Queue ID", "Event", "Detail", "Message UUID"],
        [
            (
                entry["occurred_at"],
                entry["postfix_queue_id"] or "—",
                entry["event"],
                entry["detail"] or "—",
                entry["message_uuid"] or "—",
            )
            for entry in page["items"]
        ],
        json_data=page,
        empty="No transport entries matched.",
    )


@symbols_app.command("list")
@handle_errors
def list_symbols() -> None:
    """List Rspamd symbols with their descriptions and weights."""
    with open_client() as client:
        groups = client.get("/symbols")
    output.print_table(
        "Symbols",
        ["Group", "Symbol", "Weight", "Description"],
        [
            (
                group["group"],
                rule["symbol"],
                rule["weight"],
                rule.get("description") or "—",
            )
            for group in groups
            for rule in group["rules"]
        ],
        json_data=groups,
        empty="Rspamd reported no symbols.",
    )


@symbols_app.command("thresholds")
@handle_errors
def metric_thresholds() -> None:
    """Show the metric's action thresholds as Rspamd applies them."""
    with open_client() as client:
        data = client.get("/symbols/thresholds")
    output.print_table(
        "Metric thresholds",
        ["Action", "Score"],
        [(item["action"], item["value"]) for item in data["actions"]],
        json_data=data,
        empty="No thresholds reported.",
    )


@learn_app.command("stats")
@handle_errors
def learn_stats() -> None:
    """Show Bayes learned counts and statfile revisions."""
    with open_client() as client:
        data = client.get("/learn/stats")
    output.print_key_values("Learn statistics", data.items(), json_data=data)
