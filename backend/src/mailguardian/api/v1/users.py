"""User administration endpoints."""

import uuid as uuidlib

from fastapi import APIRouter, HTTPException, Request, status
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.models import (
    Domain,
    RecoveryCode,
    User,
    UserDomain,
    WebauthnCredential,
)
from mailguardian.schemas.auth import UserDomainRead
from mailguardian.schemas.user import UserCreate, UserRead, UserUpdate
from mailguardian.security import hash_password
from mailguardian.services import security_notices
from mailguardian.services.security_notices import notify_account_change

router = APIRouter(prefix="/users", tags=["users"])


async def _get_user_or_404(session: SessionDep, user_uuid: uuidlib.UUID) -> User:
    user = (
        await session.exec(select(User).where(User.uuid == user_uuid))
    ).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    return user


@router.get("")
async def list_users(
    _admin: AdminUserDep,
    session: SessionDep,
    is_admin: bool | None = None,
) -> list[UserRead]:
    """List users, optionally filtered by role."""
    query = select(User).order_by(User.id)  # type: ignore[attr-defined]
    if is_admin is not None:
        query = query.where(User.is_admin == is_admin)
    users = (await session.exec(query)).all()
    return [UserRead.model_validate(u) for u in users]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_user(payload: UserCreate, admin: AdminUserDep, session: SessionDep) -> UserRead:
    """Create a user; passwords are hashed with Argon2id."""
    email = payload.email.lower()
    existing = (await session.exec(select(User).where(User.email == email))).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists",
        )
    user = User(
        email=email,
        name=payload.name,
        password_hash=hash_password(payload.password),
        is_admin=payload.is_admin,
    )
    session.add(user)
    await log_action(
        session,
        action="user.create",
        actor_id=admin.id,
        target_type="user",
        target_id=user.uuid,
        detail={"email": user.email, "is_admin": user.is_admin},
    )
    await session.commit()
    await session.refresh(user)
    return UserRead.model_validate(user)


@router.get("/{user_uuid}/domains")
async def list_user_domains(
    user_uuid: uuidlib.UUID, _admin: AdminUserDep, session: SessionDep
) -> list[UserDomainRead]:
    """The domains a user belongs to, with their admin flags."""
    user = await _get_user_or_404(session, user_uuid)
    rows = await session.exec(
        select(UserDomain, Domain)
        .where(UserDomain.user_id == user.id)
        .where(Domain.id == UserDomain.domain_id)
        .order_by(Domain.name)  # type: ignore[attr-defined]
    )
    return [
        UserDomainRead(
            uuid=domain.uuid, domain_name=domain.name, is_admin=link.is_admin
        )
        for link, domain in rows.all()
    ]


@router.get("/{user_uuid}")
async def get_user(user_uuid: uuidlib.UUID, _admin: AdminUserDep, session: SessionDep) -> UserRead:
    """Fetch one user."""
    return UserRead.model_validate(await _get_user_or_404(session, user_uuid))


@router.patch("/{user_uuid}")
async def update_user(
    user_uuid: uuidlib.UUID,
    payload: UserUpdate,
    admin: AdminUserDep,
    session: SessionDep,
    request: Request,
) -> UserRead:
    """Update a user; direct password sets, role and active changes."""
    user = await _get_user_or_404(session, user_uuid)

    if user.id == admin.id and (
        payload.is_admin is False or payload.is_active is False
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Administrators cannot demote or deactivate themselves",
        )

    context = security_notices.security_context(request)
    changed = False
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
        changed = True
        await log_action(
            session,
            action="user.password_set",
            actor_id=admin.id,
            target_type="user",
            target_id=user.uuid,
            ip=context.ip,
            detail={"user_agent": context.user_agent},
        )
        # The affected user hears about it, always (#265): an
        # administrator-set password is a security event for them.
        await notify_account_change(
            session,
            user=user,
            context=context,
            summary="An administrator set a new password for your account",
        )
    if payload.name is not None:
        user.name = payload.name
        changed = True
    if payload.is_admin is not None:
        user.is_admin = payload.is_admin
        changed = True
    if payload.is_active is not None:
        user.is_active = payload.is_active
        changed = True
    if changed:
        session.add(user)
        await log_action(
            session,
            action="user.update",
            actor_id=admin.id,
            target_type="user",
            target_id=user.uuid,
        )
        await session.commit()
        await session.refresh(user)
    return UserRead.model_validate(user)


@router.delete("/{user_uuid}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_user(
    user_uuid: uuidlib.UUID, admin: AdminUserDep, session: SessionDep
) -> None:
    """Deactivate a user: sessions stop working, history is preserved."""
    user = await _get_user_or_404(session, user_uuid)
    if user.id == admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Administrators cannot deactivate themselves",
        )
    user.is_active = False
    session.add(user)
    await log_action(
        session,
        action="user.deactivate",
        actor_id=admin.id,
        target_type="user",
        target_id=user.uuid,
    )
    await session.commit()


@router.delete("/{user_uuid}/totp", status_code=status.HTTP_204_NO_CONTENT)
async def reset_totp(
    user_uuid: uuidlib.UUID, admin: AdminUserDep, session: SessionDep, request: Request
) -> None:
    """Reset a user's TOTP enrollment and recovery codes."""
    user = await _get_user_or_404(session, user_uuid)
    user.totp_secret = None
    user.totp_enabled = False
    session.add(user)
    for code in (
        await session.exec(select(RecoveryCode).where(RecoveryCode.user_id == user.id))
    ).all():
        await session.delete(code)
    context = security_notices.security_context(request)
    await log_action(
        session,
        action="user.totp_reset",
        actor_id=admin.id,
        target_type="user",
        target_id=user.uuid,
        ip=context.ip,
        detail={"user_agent": context.user_agent},
    )
    await notify_account_change(
        session,
        user=user,
        context=context,
        summary="An administrator reset your TOTP authenticator",
    )
    await session.commit()


@router.delete("/{user_uuid}/passkeys", status_code=status.HTTP_204_NO_CONTENT)
async def reset_passkeys(
    user_uuid: uuidlib.UUID, admin: AdminUserDep, session: SessionDep, request: Request
) -> None:
    """Remove all of a user's passkeys."""
    user = await _get_user_or_404(session, user_uuid)
    for credential in (
        await session.exec(
            select(WebauthnCredential).where(WebauthnCredential.user_id == user.id)
        )
    ).all():
        await session.delete(credential)
    context = security_notices.security_context(request)
    await log_action(
        session,
        action="user.passkeys_reset",
        actor_id=admin.id,
        target_type="user",
        target_id=user.uuid,
        ip=context.ip,
        detail={"user_agent": context.user_agent},
    )
    await notify_account_change(
        session,
        user=user,
        context=context,
        summary="An administrator removed all passkeys from your account",
    )
    await session.commit()
