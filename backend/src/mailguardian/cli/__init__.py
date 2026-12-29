"""mgctl — the MailGuardian management CLI.

Local lifecycle commands (``create-admin``, ``db-upgrade``, ``upgrade``,
``policy-sync``, ``geoip-update``, ``seed-demo``) run in-process against
the database and services. Daily operations are grouped subcommands
(``queue``, ``messages``, ``ingestion``, ``lists``, ``policies``,
``domains``, ``users``, ``nodes``, ``stats``, ...) that call the running
API as a signed-in user; see ``mgctl login``.
"""

import sys

import typer

from mailguardian.cli import (
    admin_commands,
    auth_commands,
    ingestion_commands,
    lifecycle,
    message_commands,
    notify_commands,
    output,
    policy_commands,
    queue_commands,
    report_commands,
)
from mailguardian.logging import configure_logging

app = typer.Typer(help="MailGuardian management CLI", no_args_is_help=True)


@app.callback()
def _configure_output(
    json_output: bool = typer.Option(
        False, "--json", help="Print raw JSON (scripting-friendly)"
    ),
    verbose: bool = typer.Option(
        False, "--verbose", help="Show INFO-level log output on stderr"
    ),
) -> None:
    output.configure(json_output)
    # Log records go to stderr so they never pollute --json stdout
    # output; only warnings surface unless --verbose asks for more.
    configure_logging(
        stream=sys.stderr, level="INFO" if verbose else "WARNING"
    )


lifecycle.register(app)
auth_commands.register(app)
report_commands.register(app)

app.add_typer(auth_commands.tokens_app, name="tokens")
app.add_typer(queue_commands.queue_app, name="queue")
app.add_typer(message_commands.messages_app, name="messages")
app.add_typer(ingestion_commands.ingestion_app, name="ingestion")
app.add_typer(policy_commands.lists_app, name="lists")
app.add_typer(policy_commands.policies_app, name="policies")
app.add_typer(admin_commands.domains_app, name="domains")
app.add_typer(admin_commands.users_app, name="users")
app.add_typer(admin_commands.nodes_app, name="nodes")
app.add_typer(report_commands.stats_app, name="stats")
app.add_typer(report_commands.audit_app, name="audit")
app.add_typer(report_commands.transport_app, name="transport")
app.add_typer(report_commands.symbols_app, name="symbols")
app.add_typer(report_commands.learn_app, name="learn")
app.add_typer(notify_commands.notify_app, name="notify")


def main() -> None:
    """CLI entry point."""
    app()
