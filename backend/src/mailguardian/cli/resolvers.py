"""Resolve human-friendly references (names, emails) to public UUIDs."""

from uuid import UUID

from mailguardian.cli.client import ApiClient, ApiError


def as_uuid(value: str) -> str | None:
    """Return the canonical UUID string, or None if this is not a UUID."""
    try:
        return str(UUID(value))
    except ValueError:
        return None


def resolve_domain(client: ApiClient, reference: str) -> str:
    """A domain UUID from a UUID or a domain name.

    Global admins resolve against every domain (``/domains``); a domain
    admin or member only sees their own memberships in ``/auth/me``.
    """
    direct = as_uuid(reference)
    if direct:
        return direct
    wanted = reference.strip().lower()
    try:
        domains = [(domain["name"], domain["uuid"]) for domain in client.get("/domains")]
    except ApiError as exc:
        if exc.status_code != 403:
            raise
        me = client.get("/auth/me")
        domains = [
            (domain["domain_name"], domain["uuid"]) for domain in me["domains"]
        ]
    for name, domain_uuid in domains:
        if name.lower() == wanted:
            return str(domain_uuid)
    raise ApiError(f"Domain not found: {reference}")


def resolve_user(client: ApiClient, reference: str) -> str:
    """A user UUID from a UUID or an email address."""
    direct = as_uuid(reference)
    if direct:
        return direct
    users = client.get("/users")
    wanted = reference.strip().lower()
    for user in users:
        if user["email"].lower() == wanted:
            return str(user["uuid"])
    raise ApiError(f"User not found: {reference}")


def resolve_task(client: ApiClient, reference: str) -> dict:
    """A scheduler task from a UUID or its registered name."""
    direct = as_uuid(reference)
    for task in client.get("/scheduler"):
        if (direct and str(task["uuid"]) == direct) or task["name"] == reference:
            return task
    raise ApiError(f"Task not found: {reference}")


def resolve_node(client: ApiClient, reference: str) -> dict:
    """A node from a UUID or its hostname."""
    direct = as_uuid(reference)
    for node in client.get("/nodes"):
        if (direct and str(node["uuid"]) == direct) or node["hostname"] == reference:
            return node
    raise ApiError(f"Node not found: {reference}")
