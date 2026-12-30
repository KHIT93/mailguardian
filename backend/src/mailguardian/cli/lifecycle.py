"""Server-side lifecycle commands: they run in-process beside the DB."""

import asyncio
from pathlib import Path

import typer
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from that_depends import container_context

from mailguardian.models import User
from mailguardian.runtime import CoreContainer
from mailguardian.security import hash_password
from mailguardian.services import digest, instance_config, policy, retention, seed
from mailguardian.services.seed import DEMO_PASSWORD


def register(root: typer.Typer) -> None:
    """Attach the existing local lifecycle commands to the CLI root."""

    @root.command("create-admin")
    def create_admin(
        email: str = typer.Option(..., help="Email address of the administrator"),
        password: str = typer.Option(
            ..., prompt=True, hide_input=True, confirmation_prompt=True, min=8
        ),
        name: str = typer.Option(default=None, help="Display name"),
    ) -> None:
        """Create a global administrator, or promote/reset an existing user."""

        async def _run() -> None:
            async with container_context(CoreContainer):
                session = await CoreContainer.db_session()
                await _upsert_admin(session, email, password, name)

        asyncio.run(_run())

    @root.command("db-upgrade")
    def db_upgrade() -> None:
        """Apply database migrations to head."""
        _run_db_upgrade()
        typer.echo("Database is up to date")

    @root.command("upgrade")
    def upgrade() -> None:
        """Apply Alembic migrations and bring versioned config to current (#241)."""
        _run_db_upgrade()

        async def _run() -> int:
            async with container_context(CoreContainer):
                session = await CoreContainer.db_session()
                config = await instance_config.upgrade_config(session)
                await session.commit()
                return config.version

        version = asyncio.run(_run())
        typer.echo(f"Database and configuration are up to date (config v{version})")

    @root.command("policy-sync")
    def policy_sync() -> None:
        """Render the DB policy into the Redis maps Rspamd enforces."""

        async def _run() -> None:
            async with container_context(CoreContainer):
                session = await CoreContainer.db_session()
                redis = await CoreContainer.redis_client()
                try:
                    summary = await policy.sync_policy(session, redis)
                finally:
                    await redis.aclose()
                typer.echo(
                    f"Synced {summary['fields']} entries across {summary['hashes']} maps"
                )

        asyncio.run(_run())

    @root.command("geoip-update")
    def geoip_update() -> None:
        """Fetch the GeoLite2 Country database now (#235, on-demand path).

        Needs MG_GEOIP_LICENSE_KEY; the scheduler's geoip.update task does
        the same fetch on its interval.
        """

        async def _run() -> None:
            async with container_context(CoreContainer):
                service = await CoreContainer.geoip_service()
                path = await service.download()
            typer.echo(f"GeoIP database saved to {path}")

        asyncio.run(_run())

    @root.command("quarantine-retention")
    def quarantine_retention(
        days: int = typer.Argument(
            None,
            help="Days a held message survives quarantine; 0 keeps it forever. "
            "Omit to show the current retention.",
        ),
    ) -> None:
        """Show or set the global quarantine retention (#268).

        Writes the live instance configuration — the next cleanup run
        and every list rendering pick it up without a restart. A
        domain can override this on its domain policy.
        """

        async def _run() -> None:
            async with container_context(CoreContainer):
                session = await CoreContainer.db_session()
                if days is None:
                    current = await retention.global_retention_days(session)
                    typer.echo(
                        f"Held messages are deleted after {current} day(s); "
                        "per-domain policies may override this. "
                        "0 means forever."
                    )
                    return
                if days < 0:
                    raise typer.BadParameter("Retention cannot be negative")
                await retention.set_global_retention_days(session, days)
                typer.echo(
                    f"Quarantine retention set to {days} day(s); "
                    "the next cleanup run applies it — no restart needed."
                )

        asyncio.run(_run())

    @root.command("digest-frequency")
    def digest_frequency(
        frequency: str = typer.Argument(
            None,
            help="daily, weekly or off. Omit to show the current default.",
        ),
    ) -> None:
        """Show or set the default quarantine digest frequency (#269).

        Writes the live instance configuration — the next digest sweep
        picks it up without a restart. Users choose their own on the
        account page, and a domain can override this on its policy.
        """

        async def _run() -> None:
            async with container_context(CoreContainer):
                session = await CoreContainer.db_session()
                if frequency is None:
                    current = await digest.global_frequency(session)
                    typer.echo(
                        f"Default digest frequency: {current} "
                        "(users may choose their own; domains may override)."
                    )
                    return
                if frequency not in digest.FREQUENCIES:
                    raise typer.BadParameter(
                        "frequency must be daily, weekly or off"
                    )
                await digest.set_global_frequency(session, frequency)
                typer.echo(
                    f"Default digest frequency set to {frequency}; "
                    "the next sweep applies it — no restart needed."
                )

        asyncio.run(_run())

    @root.command("seed-demo")
    def seed_demo(
        messages: int = typer.Option(
            10_000, min=0, max=200_000, help="How many demo messages to register"
        ),
    ) -> None:
        """Seed demo traffic with awkward cases (development databases only).

        Domains, demo users, allow/block entries and messages — long
        subjects, empty senders, lookalike domains, unicode, released
        quarantine, learned marks — with stored EML files for the awkward
        subset so preview and detail views are real.
        """

        async def _run() -> None:
            async with container_context(CoreContainer):
                session = await CoreContainer.db_session()
                settings = await CoreContainer.settings()
                summary = await seed.seed_demo_data(
                    session, settings, messages=messages
                )
            typer.echo(
                f"Seeded {summary.messages} messages ({summary.stored} stored), "
                f"{summary.domains} domains, {summary.users} new users. "
                f"Demo sign-in: admin@demo.example / {DEMO_PASSWORD}"
            )

        asyncio.run(_run())


async def _upsert_admin(
    session: AsyncSession, email: str, password: str, name: str | None
) -> None:
    user = (
        await session.exec(select(User).where(User.email == email.lower()))
    ).first()
    if user is None:
        user = User(
            email=email.lower(),
            name=name,
            password_hash=hash_password(password),
            is_admin=True,
        )
        session.add(user)
        await session.commit()
        typer.echo(f"Created administrator {user.email}")
    else:
        user.is_admin = True
        user.password_hash = hash_password(password)
        if name:
            user.name = name
        session.add(user)
        await session.commit()
        typer.echo(f"Updated administrator {user.email}")


def _run_db_upgrade() -> None:
    """Apply Alembic migrations to head."""
    from alembic.config import Config

    from alembic import command

    backend_root = Path(__file__).resolve().parents[2]
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "alembic"))
    command.upgrade(config, "head")
