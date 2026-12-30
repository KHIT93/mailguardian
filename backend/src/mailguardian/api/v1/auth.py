"""Authentication endpoints: sessions, TOTP, passkeys, recovery codes."""

import hmac
import uuid
from datetime import timedelta
from typing import Annotated, Any

import pyotp
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func
from sqlmodel import select
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import (
    InvalidAuthenticationResponse,
    InvalidJSONStructure,
    InvalidRegistrationResponse,
)
from webauthn.helpers.structs import PublicKeyCredentialDescriptor

from mailguardian.api.deps import CurrentUserDep, GeoIPDep, SessionDep, bearer_scheme
from mailguardian.audit import assert_sign_in_allowed, log_action
from mailguardian.config import get_settings
from mailguardian.models import (
    Domain,
    RecoveryCode,
    User,
    UserDomain,
    UserSession,
    WebauthnChallenge,
    WebauthnCredential,
)
from mailguardian.schemas.auth import (
    BootstrapRequest,
    FirstRunStatus,
    LoginRequest,
    MeResponse,
    PasskeyFinishRequest,
    PasskeyLoginBeginRequest,
    PasskeyRead,
    RecoveryCodesResponse,
    RegenerateRecoveryRequest,
    TokenResponse,
    TotpRegisterResponse,
    TotpVerifyRequest,
    UpdateProfileRequest,
    UserDomainRead,
)
from mailguardian.security import (
    generate_recovery_codes,
    hash_password,
    hash_token,
    needs_rehash,
    new_session_token,
    verify_password,
)
from mailguardian.services import security_notices, signin_detection
from mailguardian.services.security_notices import notify_account_change
from mailguardian.utils import utcnow

router = APIRouter(prefix="/auth", tags=["auth"])

CHALLENGE_TTL = timedelta(minutes=5)


_client_ip = security_notices.client_ip


async def _issue_session(
    session: SessionDep, user: User, request: Request
) -> tuple[UserSession, str]:
    """Create a session row and return it with the raw token."""
    settings = get_settings()
    token = new_session_token()
    user_session = UserSession(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=utcnow() + timedelta(minutes=settings.session_ttl_minutes),
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    session.add(user_session)
    await session.commit()
    return user_session, token


async def _user_count(session: SessionDep) -> int:
    result = await session.exec(select(func.count()).select_from(User))
    return result.one()


@router.get("/first-run")
async def first_run(session: SessionDep) -> FirstRunStatus:
    """Whether the console still needs its first administrator.

    Public on purpose: the sign-in page needs to know whether to offer
    the first-run screen, and revealing *that no admin exists yet* is
    safe — it is the bootstrap state every fresh install is in.
    """
    return FirstRunStatus(needs_bootstrap=await _user_count(session) == 0)


@router.post("/bootstrap", status_code=status.HTTP_201_CREATED)
async def bootstrap(
    payload: BootstrapRequest, request: Request, session: SessionDep
) -> TokenResponse:
    """Create the first administrator when no users exist yet."""
    if await _user_count(session) > 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bootstrap is only available while no users exist",
        )
    expected_token = get_settings().bootstrap_token
    if expected_token:
        provided = payload.bootstrap_token or ""
        if not hmac.compare_digest(
            provided.encode(), expected_token.encode()
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "bootstrap_token_invalid",
                    "message": "A valid setup token is required",
                },
            )
    user = User(
        email=payload.email.lower(),
        name=payload.name,
        password_hash=hash_password(payload.password),
        is_admin=True,
    )
    session.add(user)
    await log_action(
        session,
        action="user.bootstrap",
        detail={"email": user.email},
        ip=_client_ip(request),
    )
    await session.commit()
    await session.refresh(user)
    user_session, token = await _issue_session(session, user, request)
    return TokenResponse(
        token=token, expires_at=user_session.expires_at, user=user  # type: ignore[arg-type]
    )


@router.post("/login")
async def login(
    payload: LoginRequest, request: Request, session: SessionDep, geoip: GeoIPDep
) -> TokenResponse:
    """Sign in with email and password, completed by TOTP or a recovery code."""
    ip = _client_ip(request)
    await assert_sign_in_allowed(session, ip)
    user = (
        await session.exec(select(User).where(User.email == payload.email.lower()))
    ).first()
    if (
        user is None
        or user.password_hash is None
        or not verify_password(user.password_hash, payload.password)
    ):
        await log_action(
            session, action="auth.login_failed", detail={"email": payload.email}, ip=ip
        )
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "invalid_credentials", "message": "Invalid email or password"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "account_disabled", "message": "Account is disabled"},
        )
    if user.totp_enabled and not (payload.totp_code or payload.recovery_code):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "mfa_required",
                "message": "TOTP or recovery code required",
            },
        )
    if user.totp_enabled:
        verified = False
        if payload.totp_code:
            verified = pyotp.TOTP(user.totp_secret).verify(payload.totp_code, valid_window=1)
        elif payload.recovery_code:
            verified = await _consume_recovery_code(session, user, payload.recovery_code)
        if not verified:
            await log_action(
                session,
                action="auth.mfa_failed",
                actor_id=user.id,
                detail={"email": user.email},
                ip=ip,
            )
            await session.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "mfa_invalid", "message": "Invalid TOTP or recovery code"},
            )
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
        session.add(user)
    user_session, token = await _issue_session(session, user, request)
    await log_action(
        session, action="auth.login", actor_id=user.id, detail={"email": user.email}, ip=ip
    )
    await session.commit()
    # Observed, never blocking (#266): the sign-in above is already
    # committed; detection failures roll back their own writes only.
    await signin_detection.record_sign_in(
        session,
        user=user,
        context=security_notices.security_context(request),
        geoip=geoip,
    )
    return TokenResponse(
        token=token, expires_at=user_session.expires_at, user=user  # type: ignore[arg-type]
    )


async def _consume_recovery_code(session: SessionDep, user: User, code: str) -> bool:
    """Mark a recovery code as used; report whether it was valid."""
    entry = (
        await session.exec(
            select(RecoveryCode)
            .where(RecoveryCode.user_id == user.id)
            .where(RecoveryCode.code_hash == hash_token(code))
            .where(RecoveryCode.used_at.is_(None))
        )
    ).first()
    if entry is None:
        return False
    entry.used_at = utcnow()
    session.add(entry)
    return True


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    user: CurrentUserDep,
    request: Request,
    session: SessionDep,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
    ],
) -> None:
    """Revoke the current session."""
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    user_session = (
        await session.exec(
            select(UserSession).where(UserSession.token_hash == hash_token(credentials.credentials))
        )
    ).first()
    if user_session is not None:
        user_session.revoked_at = utcnow()
        session.add(user_session)
        await log_action(session, action="auth.logout", actor_id=user.id, ip=_client_ip(request))
        await session.commit()


@router.get("/me")
async def me(user: CurrentUserDep, session: SessionDep) -> MeResponse:
    """The signed-in user with their domain memberships."""
    rows = await session.exec(
        select(UserDomain, Domain)
        .where(UserDomain.user_id == user.id)
        .where(Domain.id == UserDomain.domain_id)
    )
    memberships = [
        UserDomainRead(
            uuid=domain.uuid, domain_name=domain.name, is_admin=link.is_admin
        )
        for link, domain in rows.all()
    ]
    return MeResponse(user=user, domains=memberships)  # type: ignore[arg-type]


@router.patch("/me")
async def update_profile(
    payload: UpdateProfileRequest, user: CurrentUserDep, session: SessionDep, request: Request
) -> MeResponse:
    """Self-service profile and password updates."""
    password_changed = payload.new_password is not None
    if password_changed:
        if not payload.current_password or not user.password_hash:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current password is required to set a new one",
            )
        if not verify_password(user.password_hash, payload.current_password):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current password is incorrect",
            )
        user.password_hash = hash_password(payload.new_password)
    if payload.name is not None:
        user.name = payload.name
    # Digest preferences (#269): omitted keeps the current setting; an
    # explicit null returns to inheriting the effective default.
    updates = payload.model_fields_set
    if "digest_frequency" in updates:
        user.digest_frequency = payload.digest_frequency
    if "digest_metadata_level" in updates:
        user.digest_metadata_level = payload.digest_metadata_level
    session.add(user)
    context = security_notices.security_context(request)
    await log_action(
        session,
        action="user.self_update",
        actor_id=user.id,
        ip=context.ip,
        detail={"user_agent": context.user_agent, "password_changed": password_changed},
    )
    if password_changed:
        await notify_account_change(
            session, user=user, context=context, summary="Your password was changed"
        )
    await session.commit()
    await session.refresh(user)
    return await me(user, session)


@router.post("/totp/register")
async def totp_register(user: CurrentUserDep, session: SessionDep) -> TotpRegisterResponse:
    """Start TOTP enrollment: generate a secret and provisioning URI."""
    secret = pyotp.random_base32()
    user.totp_secret = secret
    user.totp_enabled = False
    session.add(user)
    await session.commit()
    uri = pyotp.totp.TOTP(secret).provisioning_uri(
        name=user.email, issuer_name=get_settings().totp_issuer
    )
    return TotpRegisterResponse(secret=secret, otpauth_uri=uri)


@router.post("/totp/verify")
async def totp_verify(
    payload: TotpVerifyRequest, user: CurrentUserDep, session: SessionDep, request: Request
) -> RecoveryCodesResponse:
    """Confirm TOTP enrollment with a valid code; issue recovery codes once."""
    if not user.totp_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No pending TOTP enrollment",
        )
    if not pyotp.TOTP(user.totp_secret).verify(payload.code, valid_window=1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid TOTP code",
        )
    user.totp_enabled = True
    session.add(user)
    codes = await _replace_recovery_codes(session, user)
    context = security_notices.security_context(request)
    await log_action(
        session,
        action="auth.totp_enabled",
        actor_id=user.id,
        ip=context.ip,
        detail={"user_agent": context.user_agent},
    )
    await notify_account_change(
        session,
        user=user,
        context=context,
        summary="Your TOTP authenticator was enabled",
    )
    await session.commit()
    return RecoveryCodesResponse(codes=codes)


async def _replace_recovery_codes(session: SessionDep, user: User) -> list[str]:
    """Regenerate the user's recovery codes; return the plain codes."""
    for old in (
        await session.exec(select(RecoveryCode).where(RecoveryCode.user_id == user.id))
    ).all():
        await session.delete(old)
    codes = generate_recovery_codes()
    for code in codes:
        session.add(RecoveryCode(user_id=user.id, code_hash=hash_token(code)))
    return codes


@router.post("/totp/disable", status_code=status.HTTP_204_NO_CONTENT)
async def totp_disable(
    payload: TotpVerifyRequest, user: CurrentUserDep, session: SessionDep, request: Request
) -> None:
    """Disable TOTP (requires a valid code); removes recovery codes too."""
    if not user.totp_enabled or not user.totp_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="TOTP is not enabled",
        )
    if not pyotp.TOTP(user.totp_secret).verify(payload.code, valid_window=1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid TOTP code",
        )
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
        action="auth.totp_disabled",
        actor_id=user.id,
        ip=context.ip,
        detail={"user_agent": context.user_agent},
    )
    await notify_account_change(
        session,
        user=user,
        context=context,
        summary="Your TOTP authenticator was disabled",
    )
    await session.commit()


@router.post("/recovery-codes")
async def regenerate_recovery_codes(
    payload: RegenerateRecoveryRequest,
    user: CurrentUserDep,
    session: SessionDep,
    request: Request,
) -> RecoveryCodesResponse:
    """Regenerate recovery codes after confirming the password."""
    if not user.password_hash or not verify_password(
        user.password_hash, payload.password
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password is incorrect",
        )
    codes = await _replace_recovery_codes(session, user)
    context = security_notices.security_context(request)
    await log_action(
        session,
        action="auth.recovery_codes_regenerated",
        actor_id=user.id,
        ip=context.ip,
        detail={"user_agent": context.user_agent},
    )
    await notify_account_change(
        session,
        user=user,
        context=context,
        summary="Your recovery codes were regenerated",
    )
    await session.commit()
    return RecoveryCodesResponse(codes=codes)


@router.post("/passkeys/register/begin")
async def passkey_register_begin(
    user: CurrentUserDep, session: SessionDep
) -> Response:
    """Start a passkey registration for the signed-in user."""
    settings = get_settings()
    existing = (
        await session.exec(
            select(WebauthnCredential).where(WebauthnCredential.user_id == user.id)
        )
    ).all()
    options = generate_registration_options(
        rp_id=settings.rp_id,
        rp_name=settings.app_name,
        user_name=user.email,
        user_id=str(user.uuid).encode(),
        user_display_name=user.name or user.email,
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=cred.credential_id) for cred in existing
        ],
    )
    session.add(
        WebauthnChallenge(
            challenge=bytes_to_base64url(options.challenge),
            user_id=user.id,
            purpose="registration",
            expires_at=utcnow() + CHALLENGE_TTL,
        )
    )
    await session.commit()
    return Response(content=options_to_json(options), media_type="application/json")


async def _latest_challenge(
    session: SessionDep, purpose: str, user_id: int | None
) -> WebauthnChallenge | None:
    query = (
        select(WebauthnChallenge)
        .where(WebauthnChallenge.purpose == purpose)
        .where(WebauthnChallenge.expires_at > utcnow())
        .order_by(WebauthnChallenge.created_at.desc())  # type: ignore[attr-defined]
    )
    if user_id is not None:
        query = query.where(WebauthnChallenge.user_id == user_id)
    return (await session.exec(query)).first()


@router.post("/passkeys/register/finish", status_code=status.HTTP_201_CREATED)
async def passkey_register_finish(
    payload: PasskeyFinishRequest, user: CurrentUserDep, session: SessionDep, request: Request
) -> dict[str, Any]:
    """Verify and store a newly registered passkey."""
    settings = get_settings()
    challenge = await _latest_challenge(session, "registration", user.id)
    if challenge is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No pending passkey registration",
        )
    try:
        verified = verify_registration_response(
            credential=payload.credential,
            expected_challenge=base64url_to_bytes(challenge.challenge),
            expected_rp_id=settings.rp_id,
            expected_origin=settings.rp_origin,
            require_user_verification=False,
        )
    except (InvalidRegistrationResponse, InvalidJSONStructure) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Passkey verification failed: {exc}",
        ) from exc
    credential = WebauthnCredential(
        user_id=user.id,
        credential_id=verified.credential_id,
        public_key=verified.credential_public_key,
        sign_count=verified.sign_count,
        label=payload.label,
    )
    session.add(credential)
    for row in (
        await session.exec(
            select(WebauthnChallenge)
            .where(WebauthnChallenge.purpose == "registration")
            .where(WebauthnChallenge.user_id == user.id)
        )
    ).all():
        await session.delete(row)
    context = security_notices.security_context(request)
    await log_action(
        session,
        action="auth.passkey_registered",
        actor_id=user.id,
        ip=context.ip,
        detail={"user_agent": context.user_agent},
    )
    await notify_account_change(
        session,
        user=user,
        context=context,
        summary="A passkey was added to your account",
    )
    await session.commit()
    return {"ok": True}


@router.get("/passkeys")
async def list_passkeys(user: CurrentUserDep, session: SessionDep) -> list[PasskeyRead]:
    """List the signed-in user's registered passkeys."""
    rows = (
        await session.exec(
            select(WebauthnCredential)
            .where(WebauthnCredential.user_id == user.id)
            .order_by(WebauthnCredential.id)
        )
    ).all()
    return [
        PasskeyRead(
            uuid=c.uuid, label=c.label, created_at=c.created_at, last_used_at=c.last_used_at
        )
        for c in rows
    ]


@router.delete("/passkeys/{credential_uuid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_passkey(
    credential_uuid: uuid.UUID, user: CurrentUserDep, session: SessionDep, request: Request
) -> None:
    """Remove one of the signed-in user's passkeys."""
    credential = (
        await session.exec(
            select(WebauthnCredential).where(WebauthnCredential.uuid == credential_uuid)
        )
    ).first()
    if credential is None or credential.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Passkey not found"
        )
    await session.delete(credential)
    context = security_notices.security_context(request)
    await log_action(
        session,
        action="auth.passkey_deleted",
        actor_id=user.id,
        target_type="webauthn_credential",
        target_id=credential.uuid,
        ip=context.ip,
        detail={"user_agent": context.user_agent},
    )
    await notify_account_change(
        session,
        user=user,
        context=context,
        summary="A passkey was removed from your account",
    )
    await session.commit()


@router.post("/passkeys/login/begin")
async def passkey_login_begin(
    payload: PasskeyLoginBeginRequest, session: SessionDep
) -> Response:
    """Start a passkey sign-in for an account."""
    settings = get_settings()
    user = (
        await session.exec(select(User).where(User.email == payload.email.lower()))
    ).first()
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No passkey found for this account",
        )
    credentials = (
        await session.exec(
            select(WebauthnCredential).where(WebauthnCredential.user_id == user.id)
        )
    ).all()
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No passkey found for this account",
        )
    options = generate_authentication_options(
        rp_id=settings.rp_id,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=cred.credential_id) for cred in credentials
        ],
    )
    session.add(
        WebauthnChallenge(
            challenge=bytes_to_base64url(options.challenge),
            user_id=user.id,
            purpose="login",
            expires_at=utcnow() + CHALLENGE_TTL,
        )
    )
    await session.commit()
    return Response(content=options_to_json(options), media_type="application/json")


@router.post("/passkeys/login/finish")
async def passkey_login_finish(
    payload: PasskeyFinishRequest, request: Request, session: SessionDep, geoip: GeoIPDep
) -> TokenResponse:
    """Complete a passkey sign-in and issue a session token."""
    settings = get_settings()
    ip = _client_ip(request)
    await assert_sign_in_allowed(session, ip)
    challenge = await _latest_challenge(session, "login", None)
    if challenge is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No pending passkey sign-in",
        )
    credential_id = payload.credential.get("id")
    if not isinstance(credential_id, str):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed credential",
        )
    credential = (
        await session.exec(
            select(WebauthnCredential).where(
                WebauthnCredential.credential_id == base64url_to_bytes(credential_id)
            )
        )
    ).first()
    if credential is None:
        await log_action(session, action="auth.passkey_login_failed", ip=ip)
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unknown passkey",
        )
    try:
        verified = verify_authentication_response(
            credential=payload.credential,
            expected_challenge=base64url_to_bytes(challenge.challenge),
            expected_rp_id=settings.rp_id,
            expected_origin=settings.rp_origin,
            credential_public_key=credential.public_key,
            credential_current_sign_count=credential.sign_count,
            require_user_verification=False,
        )
    except (InvalidAuthenticationResponse, InvalidJSONStructure) as exc:
        await log_action(session, action="auth.passkey_login_failed", ip=ip)
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Passkey verification failed: {exc}",
        ) from exc
    credential.sign_count = verified.new_sign_count
    credential.last_used_at = utcnow()
    session.add(credential)
    for row in (
        await session.exec(
            select(WebauthnChallenge)
            .where(WebauthnChallenge.purpose == "login")
            .where(WebauthnChallenge.user_id == credential.user_id)
        )
    ).all():
        await session.delete(row)
    user = await session.get(User, credential.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is disabled",
        )
    user_session, token = await _issue_session(session, user, request)
    ip = _client_ip(request)
    await log_action(
        session,
        action="auth.passkey_login",
        actor_id=user.id,
        detail={"email": user.email},
        ip=ip,
    )
    await session.commit()
    # Observed, never blocking (#266) — same as the password path.
    await signin_detection.record_sign_in(
        session,
        user=user,
        context=security_notices.security_context(request),
        geoip=geoip,
    )
    return TokenResponse(
        token=token, expires_at=user_session.expires_at, user=user  # type: ignore[arg-type]
    )
