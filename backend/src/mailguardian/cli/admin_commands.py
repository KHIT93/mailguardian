"""Administration: domains and memberships, users, nodes."""

from typing import Any

import typer

from mailguardian.cli import output
from mailguardian.cli.client import ApiError, handle_errors, open_client
from mailguardian.cli.resolvers import resolve_domain, resolve_node, resolve_user

domains_app = typer.Typer(help="Manage mail domains and memberships")
users_app = typer.Typer(help="Manage users")
nodes_app = typer.Typer(help="Register and inspect nodes")
members_app = typer.Typer(help="Manage domain memberships")


def _domain_row(domain: dict[str, Any]) -> tuple[Any, ...]:
    return (
        domain["uuid"],
        domain["name"],
        "yes" if domain["outbound_enabled"] else "no",
        ", ".join(domain["allowed_outbound_ips"]) or "—",
        domain["created_at"],
    )


DOMAIN_COLUMNS = ["UUID", "Domain", "Outbound", "Allowed outbound IPs", "Created"]


@domains_app.command("list")
@handle_errors
def list_domains() -> None:
    """List all mail domains."""
    with open_client() as client:
        domains = client.get("/domains")
    output.print_table(
        "Domains",
        DOMAIN_COLUMNS,
        [_domain_row(domain) for domain in domains],
        json_data=domains,
        empty="No domains yet.",
    )


@domains_app.command("show")
@handle_errors
def show_domain(domain: str = typer.Argument(..., help="Domain name or UUID")) -> None:
    """Show one mail domain."""
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain)
        data = client.get(f"/domains/{domain_uuid}")
    output.print_key_values(
        f"Domain {data['name']}",
        [
            ("UUID", data["uuid"]),
            ("Outbound", "enabled" if data["outbound_enabled"] else "disabled"),
            ("Allowed outbound IPs", ", ".join(data["allowed_outbound_ips"]) or "—"),
            ("Created", data["created_at"]),
            ("Updated", data["updated_at"]),
        ],
        json_data=data,
    )


@domains_app.command("create")
@handle_errors
def create_domain(
    name: str = typer.Argument(..., help="Mail domain name"),
    outbound: bool = typer.Option(False, "--outbound/--no-outbound", help="Enable outbound processing"),
    allowed_outbound_ip: list[str] = typer.Option(
        [], "--allowed-outbound-ip", help="Relay IP allowed for outbound; repeatable"
    ),
) -> None:
    """Create a mail domain."""
    with open_client() as client:
        data = client.post(
            "/domains",
            json_body={
                "name": name,
                "outbound_enabled": outbound,
                "allowed_outbound_ips": allowed_outbound_ip,
            },
        )
    output.emit_result(data, f"Created domain {data['name']} ({data['uuid']}).")


@domains_app.command("update")
@handle_errors
def update_domain(
    domain: str = typer.Argument(..., help="Domain name or UUID"),
    name: str | None = typer.Option(None, "--name", help="New domain name"),
    outbound: bool | None = typer.Option(
        None, "--outbound/--no-outbound", help="Enable or disable outbound"
    ),
    allowed_outbound_ip: list[str] = typer.Option(
        [], "--allowed-outbound-ip", help="Replace allowed outbound IPs; repeatable"
    ),
    clear_outbound_ips: bool = typer.Option(
        False, "--clear-outbound-ips", help="Remove all allowed outbound IPs"
    ),
) -> None:
    """Update a domain's name, outbound processing or relay IPs."""
    payload: dict[str, Any] = {}
    if name is not None:
        payload["name"] = name
    if outbound is not None:
        payload["outbound_enabled"] = outbound
    if clear_outbound_ips:
        payload["allowed_outbound_ips"] = []
    elif allowed_outbound_ip:
        payload["allowed_outbound_ips"] = allowed_outbound_ip
    if not payload:
        raise ApiError("No changes requested")
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain)
        data = client.patch(f"/domains/{domain_uuid}", json_body=payload)
    output.emit_result(data, f"Updated domain {data['name']}.")


@domains_app.command("delete")
@handle_errors
def delete_domain(
    domain: str = typer.Argument(..., help="Domain name or UUID"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Delete a mail domain, its memberships and domain-scoped list entries."""
    output.confirm(
        f"Delete domain {domain} (memberships and domain-scoped list entries go too)?",
        yes,
    )
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain)
        client.delete(f"/domains/{domain_uuid}")
    output.emit_result(
        {"domain": domain, "domain_uuid": domain_uuid, "status": "deleted"},
        f"Deleted domain {domain}.",
    )


@members_app.command("list")
@handle_errors
def list_members(domain: str = typer.Argument(..., help="Domain name or UUID")) -> None:
    """List the users assigned to a domain."""
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain)
        members = client.get(f"/domains/{domain_uuid}/members")
    output.print_table(
        "Domain members",
        ["User UUID", "Email", "Name", "Domain admin"],
        [
            (
                member["user"]["uuid"],
                member["user"]["email"],
                member["user"].get("name") or "—",
                "yes" if member["is_admin"] else "no",
            )
            for member in members
        ],
        json_data=members,
        empty="No members in this domain.",
    )


@members_app.command("add")
@handle_errors
def add_member(
    domain: str = typer.Argument(..., help="Domain name or UUID"),
    user: str = typer.Argument(..., help="User email or UUID"),
    domain_admin: bool = typer.Option(
        False, "--domain-admin", help="Make the user a domain administrator"
    ),
) -> None:
    """Assign a user to a domain."""
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain)
        user_uuid = resolve_user(client, user)
        member = client.post(
            f"/domains/{domain_uuid}/members",
            json_body={"user_uuid": user_uuid, "is_admin": domain_admin},
        )
    output.emit_result(
        member,
        f"Added {member['user']['email']} to {domain}"
        f"{' as domain administrator' if member['is_admin'] else ''}.",
    )


@members_app.command("remove")
@handle_errors
def remove_member(
    domain: str = typer.Argument(..., help="Domain name or UUID"),
    user: str = typer.Argument(..., help="User email or UUID"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Remove a user's membership from a domain."""
    output.confirm(f"Remove {user} from domain {domain}?", yes)
    with open_client() as client:
        domain_uuid = resolve_domain(client, domain)
        user_uuid = resolve_user(client, user)
        client.delete(f"/domains/{domain_uuid}/members/{user_uuid}")
    output.emit_result(
        {"domain_uuid": domain_uuid, "user_uuid": user_uuid, "status": "removed"},
        f"Removed {user} from domain {domain}.",
    )


domains_app.add_typer(members_app, name="members")


@users_app.command("list")
@handle_errors
def list_users(
    admin: bool | None = typer.Option(
        None, "--admin/--no-admin", help="Filter by global admin role"
    ),
) -> None:
    """List users."""
    with open_client() as client:
        users = client.get("/users", params={"is_admin": admin})
    output.print_table(
        "Users",
        ["UUID", "Email", "Name", "Admin", "Active", "TOTP"],
        [
            (
                user["uuid"],
                user["email"],
                user.get("name") or "—",
                "yes" if user["is_admin"] else "no",
                "yes" if user["is_active"] else "no",
                "on" if user["totp_enabled"] else "off",
            )
            for user in users
        ],
        json_data=users,
        empty="No users.",
    )


@users_app.command("show")
@handle_errors
def show_user(user: str = typer.Argument(..., help="User email or UUID")) -> None:
    """Show one user."""
    with open_client() as client:
        user_uuid = resolve_user(client, user)
        data = client.get(f"/users/{user_uuid}")
    output.print_key_values(
        f"User {data['email']}",
        [
            ("UUID", data["uuid"]),
            ("Name", data.get("name") or "—"),
            ("Global admin", "yes" if data["is_admin"] else "no"),
            ("Active", "yes" if data["is_active"] else "no"),
            ("TOTP", "enabled" if data["totp_enabled"] else "off"),
            ("Created", data["created_at"]),
            ("Updated", data["updated_at"]),
        ],
        json_data=data,
    )


@users_app.command("create")
@handle_errors
def create_user(
    email: str = typer.Argument(..., help="Email address"),
    password: str = typer.Option(
        ..., "--password", prompt=True, hide_input=True, confirmation_prompt=True, min=8
    ),
    name: str | None = typer.Option(None, "--name"),
    admin: bool = typer.Option(False, "--admin/--no-admin"),
) -> None:
    """Create a user with a password."""
    with open_client() as client:
        data = client.post(
            "/users",
            json_body={
                "email": email,
                "password": password,
                "name": name,
                "is_admin": admin,
            },
        )
    output.emit_result(data, f"Created user {data['email']} ({data['uuid']}).")


@users_app.command("update")
@handle_errors
def update_user(
    user: str = typer.Argument(..., help="User email or UUID"),
    name: str | None = typer.Option(None, "--name"),
    admin: bool | None = typer.Option(
        None, "--admin/--no-admin", help="Grant or revoke global admin"
    ),
    active: bool | None = typer.Option(
        None, "--active/--inactive", help="Reactivate or deactivate the account"
    ),
    password: str | None = typer.Option(
        None, "--password", help="Set a new password (prefer the interactive prompt)"
    ),
) -> None:
    """Update a user's name, admin role, active flag or password."""
    payload: dict[str, Any] = {}
    if name is not None:
        payload["name"] = name
    if admin is not None:
        payload["is_admin"] = admin
    if active is not None:
        payload["is_active"] = active
    if password is not None:
        payload["password"] = password
    if not payload:
        raise ApiError("No changes requested")
    with open_client() as client:
        user_uuid = resolve_user(client, user)
        data = client.patch(f"/users/{user_uuid}", json_body=payload)
    output.emit_result(data, f"Updated user {data['email']}.")


@users_app.command("deactivate")
@handle_errors
def deactivate_user(
    user: str = typer.Argument(..., help="User email or UUID"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Deactivate a user; sessions stop working, history is preserved."""
    output.confirm(f"Deactivate user {user}?", yes)
    with open_client() as client:
        user_uuid = resolve_user(client, user)
        client.delete(f"/users/{user_uuid}")
    output.emit_result(
        {"user": user, "user_uuid": user_uuid, "status": "deactivated"},
        f"Deactivated user {user}.",
    )


@users_app.command("reset-totp")
@handle_errors
def reset_totp(
    user: str = typer.Argument(..., help="User email or UUID"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Reset a user's TOTP enrollment and recovery codes."""
    output.confirm(f"Reset TOTP and recovery codes for {user}?", yes)
    with open_client() as client:
        user_uuid = resolve_user(client, user)
        client.delete(f"/users/{user_uuid}/totp")
    output.emit_result(
        {"user": user, "user_uuid": user_uuid, "status": "totp_reset"},
        f"Reset TOTP for {user}.",
    )


@users_app.command("reset-passkeys")
@handle_errors
def reset_passkeys(
    user: str = typer.Argument(..., help="User email or UUID"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Remove all of a user's passkeys."""
    output.confirm(f"Remove all passkeys for {user}?", yes)
    with open_client() as client:
        user_uuid = resolve_user(client, user)
        client.delete(f"/users/{user_uuid}/passkeys")
    output.emit_result(
        {"user": user, "user_uuid": user_uuid, "status": "passkeys_reset"},
        f"Removed passkeys for {user}.",
    )


@users_app.command("domains")
@handle_errors
def user_domains(user: str = typer.Argument(..., help="User email or UUID")) -> None:
    """Show the domains a user belongs to."""
    with open_client() as client:
        user_uuid = resolve_user(client, user)
        domains = client.get(f"/users/{user_uuid}/domains")
    output.print_table(
        "User domains",
        ["UUID", "Domain", "Domain admin"],
        [
            (
                domain["uuid"],
                domain["domain_name"],
                "yes" if domain["is_admin"] else "no",
            )
            for domain in domains
        ],
        json_data=domains,
        empty="The user is not a member of any domain.",
    )


def _node_status(node: dict) -> str:
    """A node's fleet state in one word (#240)."""
    if not node.get("enabled"):
        return "disabled"
    if node.get("offline"):
        return "offline"
    if node.get("last_seen_at"):
        return "online"
    return "never seen"


@nodes_app.command("list")
@handle_errors
def list_nodes() -> None:
    """List all registered nodes with their fleet state."""
    with open_client() as client:
        nodes = client.get("/nodes")
    output.print_table(
        "Nodes",
        ["UUID", "Hostname", "Kind", "Address", "Version", "Status", "Last seen", "Created"],
        [
            (
                node["uuid"],
                node["hostname"],
                node["kind"],
                node.get("address") or "—",
                node.get("version") or "—",
                _node_status(node),
                node.get("last_seen_at") or "—",
                node["created_at"],
            )
            for node in nodes
        ],
        json_data=nodes,
        empty="No nodes registered.",
    )


@nodes_app.command("show")
@handle_errors
def show_node(node: str = typer.Argument(..., help="Hostname or UUID")) -> None:
    """Show one node, with its latest heartbeat snapshot."""
    with open_client() as client:
        found = resolve_node(client, node)
        data = client.get(f"/nodes/{found['uuid']}")
    report = data.get("last_report") or {}
    queue = report.get("queue") or {}
    services = report.get("services") or {}
    output.print_key_values(
        f"Node {data['hostname']}",
        [
            ("UUID", data["uuid"]),
            ("Kind", data["kind"]),
            ("Address", data.get("address") or "—"),
            ("Version", data.get("version") or "—"),
            ("Enabled", "yes" if data["enabled"] else "no"),
            ("Status", _node_status(data)),
            ("Last seen", data.get("last_seen_at") or "—"),
            ("Queue depth", queue.get("depth", "—")),
            ("Oldest queue entry", f"{queue.get('oldest_age_minutes')} min"
                if queue.get("oldest_age_minutes") is not None else "—"),
            ("Disk", f"{report.get('disk_percent')}%" if report else "—"),
            ("Load (1/5/15)", " / ".join(str(v) for v in (report.get("load") or {}).values())
                if report else "—"),
            ("Services", ", ".join(
                f"{name}:{'up' if state.get('up') else 'down'}"
                for name, state in services.items()
            ) or "—"),
            ("Created", data["created_at"]),
            ("Updated", data["updated_at"]),
        ],
        json_data=data,
    )


@nodes_app.command("create")
@handle_errors
def create_node(
    hostname: str = typer.Argument(..., help="Node hostname"),
    kind: str = typer.Option("primary", "--kind"),
    version: str | None = typer.Option(None, "--version"),
    address: str | None = typer.Option(None, "--address"),
    enabled: bool = typer.Option(True, "--enabled/--disabled"),
) -> None:
    """Register a new node — the act that lets a machine join the fleet."""
    with open_client() as client:
        data = client.post(
            "/nodes",
            json_body={
                "hostname": hostname,
                "kind": kind,
                "version": version,
                "address": address,
                "enabled": enabled,
            },
        )
    output.emit_result(data, f"Registered node {data['hostname']} ({data['uuid']}).")


@nodes_app.command("enable")
@handle_errors
def enable_node(
    node: str = typer.Argument(..., help="Hostname or UUID"),
) -> None:
    """Re-enable a node: dispatch, offline notices and agent starts."""
    _set_node_enabled(node, True)


@nodes_app.command("disable")
@handle_errors
def disable_node(
    node: str = typer.Argument(..., help="Hostname or UUID"),
) -> None:
    """Disable a node: the retire switch — no dispatch, no notices."""
    _set_node_enabled(node, False)


def _set_node_enabled(reference: str, enabled: bool) -> None:
    with open_client() as client:
        found = resolve_node(client, reference)
        data = client.patch(f"/nodes/{found['uuid']}", json_body={"enabled": enabled})
    state = "enabled" if enabled else "disabled"
    output.emit_result(data, f"Node {data['hostname']} is {state}.")


@nodes_app.command("policy-sync")
@handle_errors
def node_policy_sync(
    node: str = typer.Argument(..., help="Hostname or UUID"),
) -> None:
    """Ask a node to re-render the live policy maps (#240)."""
    with open_client() as client:
        found = resolve_node(client, node)
        command = client.post(f"/nodes/{found['uuid']}/policy-sync")
    output.emit_result(
        command,
        f"Dispatched policy re-render to {found['hostname']} "
        f"(command {command['uuid']}, now {command['status']}).",
    )
