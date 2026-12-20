"""Domain administration endpoints."""

import re
import uuid as uuidlib

from fastapi import APIRouter, HTTPException, status
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.models import Domain, ListEntry, Message, User, UserDomain
from mailguardian.schemas.domain import (
    DOMAIN_NAME_PATTERN,
    DomainCreate,
    DomainMemberCreate,
    DomainMemberRead,
    DomainRead,
    DomainUpdate,
)
from mailguardian.schemas.user import UserRead

router = APIRouter(prefix="/domains", tags=["domains"])

_NAME_RE = re.compile(DOMAIN_NAME_PATTERN)


def _validate_name(name: str) -> str:
    if not _NAME_RE.match(name):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid domain name",
        )
    return name


async def _get_domain_or_404(session: SessionDep, domain_uuid: uuidlib.UUID) -> Domain:
    domain = (
        await session.exec(select(Domain).where(Domain.uuid == domain_uuid))
    ).first()
    if domain is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found"
        )
    return domain


@router.get("")
async def list_domains(_admin: AdminUserDep, session: SessionDep) -> list[DomainRead]:
    """List all mail domains."""
    domains = (await session.exec(select(Domain).order_by(Domain.id))).all()  # type: ignore[attr-defined]
    return [DomainRead.model_validate(d) for d in domains]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_domain(
    payload: DomainCreate, admin: AdminUserDep, session: SessionDep
) -> DomainRead:
    """Create a mail domain to process inbound/outbound mail for."""
    name = _validate_name(payload.name.strip().lower())
    existing = (await session.exec(select(Domain).where(Domain.name == name))).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A domain with this name already exists",
        )
    domain = Domain(
        name=name,
        outbound_enabled=payload.outbound_enabled,
        allowed_outbound_ips=payload.allowed_outbound_ips,
    )
    session.add(domain)
    await log_action(
        session,
        action="domain.create",
        actor_id=admin.id,
        target_type="domain",
        target_id=domain.uuid,
        detail={"name": domain.name},
    )
    await session.commit()
    await session.refresh(domain)
    return DomainRead.model_validate(domain)


@router.get("/{domain_uuid}")
async def get_domain(
    domain_uuid: uuidlib.UUID, _admin: AdminUserDep, session: SessionDep
) -> DomainRead:
    """Fetch one mail domain."""
    return DomainRead.model_validate(await _get_domain_or_404(session, domain_uuid))


@router.patch("/{domain_uuid}")
async def update_domain(
    domain_uuid: uuidlib.UUID, payload: DomainUpdate, admin: AdminUserDep, session: SessionDep
) -> DomainRead:
    """Update a mail domain: name, outbound processing, relay IPs."""
    domain = await _get_domain_or_404(session, domain_uuid)
    if payload.name is not None:
        name = _validate_name(payload.name.strip().lower())
        existing = (
            await session.exec(select(Domain).where(Domain.name == name))
        ).first()
        if existing is not None and existing.id != domain.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A domain with this name already exists",
            )
        domain.name = name
    if payload.outbound_enabled is not None:
        domain.outbound_enabled = payload.outbound_enabled
    if payload.allowed_outbound_ips is not None:
        domain.allowed_outbound_ips = payload.allowed_outbound_ips
    session.add(domain)
    await log_action(
        session,
        action="domain.update",
        actor_id=admin.id,
        target_type="domain",
        target_id=domain.uuid,
    )
    await session.commit()
    await session.refresh(domain)
    return DomainRead.model_validate(domain)


@router.delete("/{domain_uuid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_domain(
    domain_uuid: uuidlib.UUID, admin: AdminUserDep, session: SessionDep
) -> None:
    """Delete a mail domain.

    Memberships and domain-scoped list entries are removed; registered
    messages keep their history with the domain reference cleared.
    """
    domain = await _get_domain_or_404(session, domain_uuid)
    for link in (
        await session.exec(select(UserDomain).where(UserDomain.domain_id == domain.id))
    ).all():
        await session.delete(link)
    for entry in (
        await session.exec(select(ListEntry).where(ListEntry.domain_id == domain.id))
    ).all():
        await session.delete(entry)
    for message in (await session.exec(select(Message).where(Message.domain_id == domain.id))).all():
        message.domain_id = None
        session.add(message)
    await log_action(
        session,
        action="domain.delete",
        actor_id=admin.id,
        target_type="domain",
        target_id=domain.uuid,
        detail={"name": domain.name},
    )
    await session.delete(domain)
    await session.commit()


@router.get("/{domain_uuid}/members")
async def list_members(
    domain_uuid: uuidlib.UUID, _admin: AdminUserDep, session: SessionDep
) -> list[DomainMemberRead]:
    """List the users assigned to a domain."""
    domain = await _get_domain_or_404(session, domain_uuid)
    rows = await session.exec(
        select(UserDomain, User)
        .where(UserDomain.domain_id == domain.id)
        .where(User.id == UserDomain.user_id)
        .order_by(UserDomain.id)  # type: ignore[attr-defined]
    )
    return [
        DomainMemberRead(user=UserRead.model_validate(user), is_admin=link.is_admin)
        for link, user in rows.all()
    ]


@router.post("/{domain_uuid}/members", status_code=status.HTTP_201_CREATED)
async def add_member(
    domain_uuid: uuidlib.UUID,
    payload: DomainMemberCreate,
    admin: AdminUserDep,
    session: SessionDep,
) -> DomainMemberRead:
    """Assign a user to a domain, optionally as its administrator."""
    domain = await _get_domain_or_404(session, domain_uuid)
    user = (
        await session.exec(select(User).where(User.uuid == payload.user_uuid))
    ).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    existing = (
        await session.exec(
            select(UserDomain)
            .where(UserDomain.domain_id == domain.id)
            .where(UserDomain.user_id == user.id)
        )
    ).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member of this domain",
        )
    link = UserDomain(
        user_id=user.id, domain_id=domain.id, is_admin=payload.is_admin
    )
    session.add(link)
    await log_action(
        session,
        action="domain.member_added",
        actor_id=admin.id,
        target_type="domain",
        target_id=domain.uuid,
        detail={"user_uuid": str(user.uuid), "is_admin": payload.is_admin},
    )
    await session.commit()
    return DomainMemberRead(user=UserRead.model_validate(user), is_admin=link.is_admin)


@router.delete("/{domain_uuid}/members/{user_uuid}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    domain_uuid: uuidlib.UUID,
    user_uuid: uuidlib.UUID,
    admin: AdminUserDep,
    session: SessionDep,
) -> None:
    """Remove a user's assignment to a domain."""
    domain = await _get_domain_or_404(session, domain_uuid)
    user = (
        await session.exec(select(User).where(User.uuid == user_uuid))
    ).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    link = (
        await session.exec(
            select(UserDomain)
            .where(UserDomain.domain_id == domain.id)
            .where(UserDomain.user_id == user.id)
        )
    ).first()
    if link is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User is not a member of this domain",
        )
    await session.delete(link)
    await log_action(
        session,
        action="domain.member_removed",
        actor_id=admin.id,
        target_type="domain",
        target_id=domain.uuid,
        detail={"user_uuid": str(user.uuid)},
    )
    await session.commit()
