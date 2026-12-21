"""Shared FastAPI dependencies.

Entity wiring comes from the composition root (``runtime.CoreContainer``);
these Annotated aliases are how routes declare what they need. Request
authentication stays native FastAPI on top of ``SessionDep``.
"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import User, UserSession
from mailguardian.runtime import CoreContainer
from mailguardian.security import hash_token
from mailguardian.services.rspamd import RspamdClient
from mailguardian.utils import utcnow

bearer_scheme = HTTPBearer(auto_error=False)

SessionDep = Annotated[AsyncSession, Depends(CoreContainer.db_session)]


async def get_rspamd_client() -> AsyncIterator[RspamdClient]:
    """A Rspamd client for one request; closed afterwards."""
    client = await CoreContainer.rspamd_client()
    try:
        yield client
    finally:
        await client.aclose()


RspamdClientDep = Annotated[RspamdClient, Depends(get_rspamd_client)]


async def get_rspamd_controller_client() -> AsyncIterator[RspamdClient]:
    """A Rspamd controller client for one request; closed afterwards."""
    client = await CoreContainer.rspamd_controller_client()
    try:
        yield client
    finally:
        await client.aclose()


RspamdControllerDep = Annotated[RspamdClient, Depends(get_rspamd_controller_client)]


async def get_redis_client() -> AsyncIterator[Redis]:
    """A Redis client for one request; closed afterwards."""
    client = await CoreContainer.redis_client()
    try:
        yield client
    finally:
        await client.aclose()


RedisClientDep = Annotated[Redis, Depends(get_redis_client)]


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
