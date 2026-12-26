"""Shared FastAPI dependencies.

Entity wiring comes from the composition root (``runtime.CoreContainer``);
these Annotated aliases are how routes declare what they need. Request
authentication stays native FastAPI on top of ``SessionDep``.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from mailguardian.models import ApiToken, User, UserDomain, UserSession
from mailguardian.runtime import CoreContainer
from mailguardian.security import hash_token
from mailguardian.services.geoip import GeoIPService
from mailguardian.services.rspamd import RspamdClient
from mailguardian.utils import utcnow

bearer_scheme = HTTPBearer(auto_error=False)

SessionDep = Annotated[AsyncSession, Depends(CoreContainer.db_session)]


@dataclass
class DomainScope:
    """The domains a signed-in user may see and act on (GLOSSARY: Domain).

    Global admins are unrestricted. Everyone else is limited to the
    domains they belong to, with the subset they administrate —
    browsing follows membership, Reports follow domain administration.
    """

    unrestricted: bool = False
    member_ids: set[int] = field(default_factory=set)
    admin_ids: set[int] = field(default_factory=set)

    @property
    def can_view_reports(self) -> bool:
        """Reports are for global and domain administrators."""
        return self.unrestricted or bool(self.admin_ids)

    def allows(self, domain_id: int | None) -> bool:
        """Whether the user may see records belonging to this domain.

        Records without a domain stay admin-only: ``None`` is never a
        member's domain.
        """
        return self.unrestricted or domain_id in self.member_ids

    def administrates(self, domain_id: int | None) -> bool:
        """Whether the user may change policy for this domain."""
        return self.unrestricted or domain_id in self.admin_ids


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

# The process-wide GeoIP service (#235): resolves nothing unless the
# feature is enabled and a local database file exists.
GeoIPDep = Annotated[GeoIPService, Depends(CoreContainer.geoip_service)]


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
    now = utcnow()
    user_id: int | None = None
    user_session = (
        await session.exec(
            select(UserSession)
            .where(UserSession.token_hash == token_hash)
            .where(UserSession.revoked_at.is_(None))
            .where(UserSession.expires_at > now)
        )
    ).first()
    if user_session is not None:
        user_session.last_used_at = now
        session.add(user_session)
        user_id = user_session.user_id
    else:
        api_token = (
            await session.exec(
                select(ApiToken).where(ApiToken.token_hash == token_hash)
            )
        ).first()
        if api_token is not None:
            api_token.last_used_at = now
            session.add(api_token)
            user_id = api_token.user_id
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )
    await session.commit()
    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


async def get_domain_scope(user: CurrentUserDep, session: SessionDep) -> DomainScope:
    """Resolve the user's domain access from their memberships."""
    if user.is_admin:
        return DomainScope(unrestricted=True)
    rows = (
        await session.exec(select(UserDomain).where(UserDomain.user_id == user.id))
    ).all()
    return DomainScope(
        member_ids={row.domain_id for row in rows},
        admin_ids={row.domain_id for row in rows if row.is_admin},
    )


DomainScopeDep = Annotated[DomainScope, Depends(get_domain_scope)]


async def get_current_admin(user: CurrentUserDep) -> User:
    """Require a global administrator."""
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required",
        )
    return user


AdminUserDep = Annotated[User, Depends(get_current_admin)]
