"""Allow/block list entries and per-domain policy tuning."""

from typing import Literal

import typer

from mailguardian.cli import output
from mailguardian.cli.client import ApiError, handle_errors, open_client
from mailguardian.cli.resolvers import resolve_domain

lists_app = typer.Typer(help="Manage allow/block list entries")
policies_app = typer.Typer(help="Manage per-domain Verdict thresholds and symbol weights")


@lists_app.command("list")
@handle_errors
def list_entries(
    kind: Literal["allow", "block"] | None = typer.Option(
        None, "--kind", help="Filter by list kind"
    ),
    entry_type: Literal["sender", "host", "domain"] | None = typer.Option(
        None, "--type", help="Filter by entry type"
    ),
    domain: str | None = typer.Option(None, "--domain", help="Domain name or UUID"),
) -> None:
    """List allow/block entries (global plus entries in your domains)."""
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain) if domain else None
        entries = client.get(
            "/list-entries",
            params={
                "kind": kind,
                "entry_type": entry_type,
                "domain_uuid": domain_uuid,
            },
        )
    output.print_table(
        "Allow/block list entries",
        ["UUID", "Kind", "Type", "Value", "Domain", "Note"],
        [
            (
                entry["uuid"],
                entry["kind"],
                entry["entry_type"],
                entry["value"],
                entry["domain_name"] or "global",
                entry["note"] or "—",
            )
            for entry in entries
        ],
        json_data=entries,
        empty="No list entries.",
    )


@lists_app.command("add")
@handle_errors
def add_entry(
    kind: Literal["allow", "block"] = typer.Argument(..., help="allow or block"),
    entry_type: Literal["sender", "host", "domain"] = typer.Argument(
        ..., help="sender, host or domain"
    ),
    value: str = typer.Argument(..., help="Sender, host/IP or domain to match"),
    domain: str | None = typer.Option(
        None, "--domain", help="Scope the entry to a domain (default: global)"
    ),
    note: str | None = typer.Option(None, "--note", help="Free-form note"),
) -> None:
    """Add a sender, host or domain to the allow or block list."""
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain) if domain else None
        entry = client.post(
            "/list-entries",
            json_body={
                "kind": kind,
                "entry_type": entry_type,
                "value": value,
                "domain_uuid": domain_uuid,
                "note": note,
            },
        )
    output.emit_result(
        entry,
        f"Added {entry['kind']} {entry['entry_type']} '{entry['value']}' "
        f"({entry['uuid']}).",
    )


@lists_app.command("remove")
@handle_errors
def remove_entry(
    entry_uuid: str = typer.Argument(..., help="List entry UUID"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Remove an allow/block list entry."""
    output.confirm(f"Remove list entry {entry_uuid}?", yes)
    with open_client() as client:
        client.delete(f"/list-entries/{entry_uuid}")
    output.emit_result(
        {"uuid": entry_uuid, "status": "removed"},
        f"Removed list entry {entry_uuid}.",
    )


def _parse_symbol_scores(symbols: list[str]) -> dict[str, float]:
    scores: dict[str, float] = {}
    for item in symbols:
        name, separator, raw_weight = item.partition("=")
        if not separator or not name.strip():
            raise ApiError(f"Symbol override must be NAME=WEIGHT: {item}")
        try:
            scores[name.strip()] = float(raw_weight)
        except ValueError as exc:
            raise ApiError(f"Invalid symbol weight: {item}") from exc
    return scores


@policies_app.command("list")
@handle_errors
def list_policies() -> None:
    """List every domain policy."""
    with open_client() as client:
        policies = client.get("/domain-policies")
    output.print_table(
        "Domain policies",
        [
            "Domain",
            "UUID",
            "Reject",
            "Add header",
            "Quarantine",
            "Greylist",
            "Symbol weights",
        ],
        [
            (
                policy["domain_name"],
                policy["domain_uuid"],
                policy["reject_score"] if policy["reject_score"] is not None else "inherit",
                policy["add_header_score"]
                if policy["add_header_score"] is not None
                else "inherit",
                policy["quarantine_score"]
                if policy["quarantine_score"] is not None
                else "inherit",
                policy["greylist_score"]
                if policy["greylist_score"] is not None
                else "inherit",
                output.short_json(policy["symbol_scores"]),
            )
            for policy in policies
        ],
        json_data=policies,
        empty="No explicit domain policies; every domain inherits the global defaults.",
    )


@policies_app.command("show")
@handle_errors
def show_policy(domain: str = typer.Argument(..., help="Domain name or UUID")) -> None:
    """Show one domain's policy."""
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain)
        policy = client.get(f"/domain-policies/{domain_uuid}")
    output.print_key_values(
        f"Policy for {policy['domain_name']}",
        [
            ("Reject score", policy["reject_score"] if policy["reject_score"] is not None else "inherit"),
            ("Add header score", policy["add_header_score"] if policy["add_header_score"] is not None else "inherit"),
            ("Quarantine score", policy["quarantine_score"] if policy["quarantine_score"] is not None else "inherit"),
            ("Greylist score", policy["greylist_score"] if policy["greylist_score"] is not None else "inherit"),
            ("Symbol scores", output.short_json(policy["symbol_scores"], limit=500)),
            ("Updated", policy["updated_at"]),
        ],
        json_data=policy,
    )


@policies_app.command("set")
@handle_errors
def set_policy(
    domain: str = typer.Argument(..., help="Domain name or UUID"),
    reject_score: float | None = typer.Option(None, "--reject-score"),
    add_header_score: float | None = typer.Option(None, "--add-header-score"),
    quarantine_score: float | None = typer.Option(None, "--quarantine-score"),
    greylist_score: float | None = typer.Option(None, "--greylist-score"),
    quarantine_retention_days: int | None = typer.Option(
        None,
        "--quarantine-retention-days",
        min=0,
        max=3650,
        help="Days held mail survives quarantine for this domain; "
        "0 keeps it forever, omitted inherits the global retention (#268)",
    ),
    digest_frequency: str | None = typer.Option(
        None,
        "--digest-frequency",
        help="Quarantine digest frequency for this domain's users: "
        "daily, weekly or off; omitted inherits the global default (#269)",
    ),
    symbol: list[str] = typer.Option(
        [], "--symbol", help="Symbol weight override NAME=WEIGHT; repeatable"
    ),
) -> None:
    """Set or replace a domain's policy; omitted thresholds inherit defaults."""
    payload = {
        "reject_score": reject_score,
        "add_header_score": add_header_score,
        "quarantine_score": quarantine_score,
        "greylist_score": greylist_score,
        "quarantine_retention_days": quarantine_retention_days,
        "digest_frequency": digest_frequency,
        "symbol_scores": _parse_symbol_scores(symbol),
    }
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain)
        policy = client.put(
            f"/domain-policies/{domain_uuid}", json_body=payload
        )
    output.emit_result(
        policy,
        f"Updated policy for {policy['domain_name']}.",
    )


@policies_app.command("delete")
@handle_errors
def delete_policy(
    domain: str = typer.Argument(..., help="Domain name or UUID"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Clear a domain's policy so it inherits the defaults again."""
    output.confirm(f"Delete the policy for {domain}?", yes)
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain)
        client.delete(f"/domain-policies/{domain_uuid}")
    output.emit_result(
        {"domain": domain, "domain_uuid": domain_uuid, "status": "deleted"},
        f"Deleted policy for {domain}; it inherits the defaults again.",
    )
