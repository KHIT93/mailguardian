"""API token endpoints: long-lived bearer credentials for the CLI.

Self-service like passkeys: signed-in users list, create and revoke
their own tokens. The plaintext value is returned once at creation;
only its hash is stored.
"""

import uuid as uuidlib

from fastapi import APIRouter, HTTPException, status
from sqlmodel import select

from mailguardian.api.deps import CurrentUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.models import ApiToken
from mailguardian.schemas.api_token import (
    ApiTokenCreate,
    ApiTokenCreated,
    ApiTokenRead,
)
from mailguardian.security import hash_token, new_api_token

router = APIRouter(prefix="/auth/api-tokens", tags=["api-tokens"])


@router.get("")
async def list_api_tokens(
    user: CurrentUserDep, session: SessionDep
) -> list[ApiTokenRead]:
    """The signed-in user's API tokens, newest first."""
    rows = (
        await session.exec(
            select(ApiToken)
            .where(ApiToken.user_id == user.id)
            .order_by(ApiToken.created_at.desc(), ApiToken.id.desc())  # type: ignore[attr-defined]
        )
    ).all()
    return [ApiTokenRead.model_validate(row) for row in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_api_token(
    payload: ApiTokenCreate, user: CurrentUserDep, session: SessionDep
) -> ApiTokenCreated:
    """Create a token; the plaintext is returned once and never stored."""
    token = new_api_token()
    row = ApiToken(
        user_id=user.id,
        name=payload.name,
        token_hash=hash_token(token),
    )
    session.add(row)
    await session.flush()
    await log_action(
        session,
        action="auth.api_token_created",
        actor_id=user.id,
        target_type="api_token",
        target_id=row.uuid,
        detail={"name": row.name},
    )
    await session.commit()
    await session.refresh(row)
    return ApiTokenCreated(
        **ApiTokenRead.model_validate(row).model_dump(), token=token
    )


@router.delete("/{token_uuid}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_token(
    token_uuid: uuidlib.UUID, user: CurrentUserDep, session: SessionDep
) -> None:
    """Revoke one of the signed-in user's tokens."""
    row = (
        await session.exec(
            select(ApiToken)
            .where(ApiToken.uuid == token_uuid)
            .where(ApiToken.user_id == user.id)
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="API token not found"
        )
    await log_action(
        session,
        action="auth.api_token_revoked",
        actor_id=user.id,
        target_type="api_token",
        target_id=row.uuid,
        detail={"name": row.name},
    )
    await session.delete(row)
    await session.commit()
