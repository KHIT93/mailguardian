"""mgctl — the MailGuardian management CLI."""

import asyncio

import typer
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.db import session_factory
from mailguardian.models import User
from mailguardian.security import hash_password

app = typer.Typer(help="MailGuardian management CLI", no_args_is_help=True)


@app.command("create-admin")
def create_admin(
    email: str,
    password: str = typer.Option(
        ..., prompt=True, hide_input=True, confirmation_prompt=True, min=8
    ),
    name: str = typer.Option(default=None),
) -> None:
    """Create a global administrator, or promote/reset an existing user."""

    async def _run() -> None:
        async with session_factory() as session:
            await _upsert_admin(session, email, password, name)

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


def main() -> None:
    """CLI entry point."""
    app()
