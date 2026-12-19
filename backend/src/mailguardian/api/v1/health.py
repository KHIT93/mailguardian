"""Health endpoints."""

from fastapi import APIRouter
from sqlmodel import select

from mailguardian import __version__
from mailguardian.api.deps import SessionDep
from mailguardian.schemas.health import Health

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(session: SessionDep) -> Health:
    """Liveness probe: verifies database connectivity."""
    await session.exec(select(1))
    return Health(status="ok", version=__version__)
