"""Shared FastAPI dependencies."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.config import get_settings
from mailguardian.db import session_factory
from mailguardian.models import User, UserSession
from mailguardian.security import hash_token
from mailguardian.services.rspamd import RspamdClient, make_rspamd_client
from mailguardian.utils import utcnow

bearer_scheme = HTTPBearer(auto_error=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Yield a database session for the duration of a request."""
    async with session_factory() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_current_user(
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> User:
    """Resolve the signed-in user from the bearer session token."""
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    token_hash = hash_token(credentials.credentials)
    user_session = (
        await session.exec(
            select(UserSession)
            .where(UserSession.token_hash == token_hash)
            .where(UserSession.revoked_at.is_(None))
            .where(UserSession.expires_at > utcnow())
        )
    ).first()
    if user_session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )
    user = await session.get(User, user_session.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )
    user_session.last_used_at = utcnow()
    session.add(user_session)
    await session.commit()
    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


async def get_current_admin(user: CurrentUserDep) -> User:
    """Require a global administrator."""
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required",
        )
    return user


AdminUserDep = Annotated[User, Depends(get_current_admin)]


async def get_rspamd_client() -> AsyncIterator[RspamdClient]:
    """A Rspamd client for one request; closed afterwards."""
    settings = get_settings()
    client = make_rspamd_client(
        base_url=settings.rspamd_url, password=settings.rspamd_password
    )
    try:
        yield client
    finally:
        await client.aclose()


RspamdClientDep = Annotated[RspamdClient, Depends(get_rspamd_client)]
