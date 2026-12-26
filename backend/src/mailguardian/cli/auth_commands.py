"""Sign-in, whoami and long-lived API token management."""

import re
import socket

import typer

from mailguardian.cli import output
from mailguardian.cli.client import (
    DEFAULT_URL,
    ApiClient,
    ApiError,
    clear_profile,
    config_path,
    handle_errors,
    load_profile,
    open_client,
    save_profile,
)
from mailguardian.config import get_settings

tokens_app = typer.Typer(help="Manage long-lived API tokens")


def register(root: typer.Typer) -> None:
    """Attach login, logout and whoami to the CLI root."""

    @root.command("login")
    @handle_errors
    def login(
        email: str = typer.Option(..., "--email", prompt=True),
        password: str = typer.Option(
            ..., "--password", prompt=True, hide_input=True
        ),
        url: str | None = typer.Option(
            None,
            "--url",
            help=f"Server base URL (default: saved URL or {DEFAULT_URL})",
        ),
        totp_code: str | None = typer.Option(
            None, "--totp-code", help="TOTP code, when two-factor is enabled"
        ),
        recovery_code: str | None = typer.Option(
            None, "--recovery-code", help="Recovery code instead of a TOTP code"
        ),
        token_name: str | None = typer.Option(
            None, "--token-name", help="Name shown in the token list"
        ),
    ) -> None:
        """Sign in and store a long-lived API token in the CLI profile.

        Uses the normal password (and TOTP/recovery) sign-in once, mints
        a named API token, revokes the short-lived session and saves the
        token with mode 0600.
        """
        base_url = (
            url
            or get_settings().cli_url
            or load_profile().get("url")
            or DEFAULT_URL
        ).rstrip("/")
        name = (token_name or f"mgctl@{socket.gethostname()}")[:100]

        payload: dict[str, str] = {"email": email, "password": password}
        if totp_code:
            payload["totp_code"] = totp_code
        if recovery_code:
            payload["recovery_code"] = recovery_code

        with ApiClient(base_url) as anonymous:
            try:
                session = anonymous.post("/auth/login", json_body=payload)
            except ApiError as exc:
                if exc.code != "mfa_required" or totp_code or recovery_code:
                    raise
                code = typer.prompt("TOTP or recovery code")
                # Six digits is an authenticator code; anything else (the
                # ABCD-1234 shape) is tried as a recovery code.
                field = "totp_code" if re.fullmatch(r"\d{6}", code) else "recovery_code"
                payload[field] = code
                session = anonymous.post("/auth/login", json_body=payload)

        session_token = session["token"]
        user = session["user"]
        with ApiClient(base_url, session_token) as session_client:
            try:
                created = session_client.post(
                    "/auth/api-tokens", json_body={"name": name}
                )
            finally:
                try:
                    session_client.post("/auth/logout")
                except ApiError:
                    pass

        path = save_profile(
            url=base_url,
            token=created["token"],
            token_uuid=created["uuid"],
            email=user["email"],
        )
        output.emit_result(
            {
                "url": base_url,
                "email": user["email"],
                "token_name": created["name"],
                "token_uuid": created["uuid"],
                "config_file": str(path),
            },
            f"Signed in to {base_url} as {user['email']}.\n"
            f"API token '{created['name']}' saved to {path}.",
        )

    @root.command("logout")
    @handle_errors
    def logout() -> None:
        """Revoke the saved API token and remove the CLI profile."""
        settings = get_settings()
        profile = load_profile()
        saved_token = profile.get("token")
        if not saved_token:
            if settings.cli_token:
                typer.secho(
                    "Using MG_CLI_TOKEN from the environment; unset it to sign out.",
                    err=True,
                )
                raise typer.Exit(code=1)
            output.emit_result(
                {"status": "not_signed_in"},
                "Not signed in (no saved profile).",
            )
            return

        token_uuid = profile.get("token_uuid")
        if token_uuid:
            try:
                with open_client() as client:
                    client.delete(f"/auth/api-tokens/{token_uuid}")
            except ApiError as exc:
                # An already-revoked or invalid token is still safe to drop
                # locally; an unreachable server must not orphan the token.
                if exc.status_code not in (401, 404):
                    raise
        clear_profile()
        output.emit_result(
            {"status": "signed_out", "config_file": str(config_path())},
            "Signed out; the API token was revoked and the profile removed.",
        )

    @root.command("whoami")
    @handle_errors
    def whoami() -> None:
        """Show the signed-in user and their domain memberships."""
        with open_client() as client:
            data = client.get("/auth/me")
        user = data["user"]
        rows = [
            ("Email", user["email"]),
            ("Name", user.get("name") or "—"),
            ("Role", "administrator" if user["is_admin"] else "user"),
            ("TOTP", "enabled" if user["totp_enabled"] else "off"),
        ]
        domains = ", ".join(
            f"{d['domain_name']}{' (admin)' if d['is_admin'] else ''}"
            for d in data["domains"]
        )
        rows.append(("Domains", domains or "—"))
        output.print_key_values("Signed-in user", rows, json_data=data)


@tokens_app.command("list")
@handle_errors
def list_tokens() -> None:
    """List the signed-in user's API tokens."""
    with open_client() as client:
        tokens = client.get("/auth/api-tokens")
    output.print_table(
        "API tokens",
        ["UUID", "Name", "Created", "Last used"],
        [
            (
                token["uuid"],
                token["name"],
                token["created_at"],
                token["last_used_at"] or "never",
            )
            for token in tokens
        ],
        json_data=tokens,
        empty="No API tokens.",
    )


@tokens_app.command("create")
@handle_errors
def create_token(
    name: str = typer.Argument(..., help="Name for the new token"),
) -> None:
    """Create a long-lived API token; the value is shown only once."""
    with open_client() as client:
        created = client.post("/auth/api-tokens", json_body={"name": name})
    output.emit_result(
        created,
        f"Created API token '{created['name']}' ({created['uuid']}).\n"
        "Store this value now — it will not be shown again:\n"
        f"{created['token']}",
    )


@tokens_app.command("revoke")
@handle_errors
def revoke_token(
    token_uuid: str = typer.Argument(..., help="Token UUID"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Revoke one of the signed-in user's API tokens."""
    output.confirm(f"Revoke API token {token_uuid}?", yes)
    with open_client() as client:
        client.delete(f"/auth/api-tokens/{token_uuid}")
    output.emit_result(
        {"uuid": token_uuid, "status": "revoked"},
        f"Revoked API token {token_uuid}.",
    )
