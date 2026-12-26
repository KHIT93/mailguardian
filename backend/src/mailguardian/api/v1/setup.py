"""First-run setup endpoints (#241).

``GET /setup/status`` is public so the wizard can tell whether this is a
fresh install, whether a bootstrap token is required, and which safe
defaults to present. ``POST /setup/complete`` is the signed-in
administrator's confirmation of those defaults; it writes the versioned
instance configuration and stamps setup complete.
"""

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import func
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.config import get_settings
from mailguardian.models import User
from mailguardian.schemas.setup import (
    SetupCompleteRequest,
    SetupCompleteResponse,
    SetupDefaults,
    SetupStatus,
)
from mailguardian.services import instance_config
from mailguardian.utils import utcnow

router = APIRouter(prefix="/setup", tags=["setup"])


async def _needs_bootstrap(session: SessionDep) -> bool:
    total = (await session.exec(select(func.count()).select_from(User))).one()
    return int(total) == 0


def _defaults(values: dict) -> SetupDefaults:
    merged = {**instance_config.SAFE_DEFAULTS, **values}
    return SetupDefaults(
        **{key: merged[key] for key in SetupDefaults.model_fields}
    )


@router.get("/status")
async def setup_status(session: SessionDep) -> SetupStatus:
    """Whether the console still needs first-run setup."""
    config = await instance_config.get_config(session)
    defaults = _defaults(config.values if config else {})
    return SetupStatus(
        needs_bootstrap=await _needs_bootstrap(session),
        requires_bootstrap_token=bool(get_settings().bootstrap_token),
        setup_completed=bool(config and config.setup_completed_at),
        config_version=(
            config.version if config else instance_config.CURRENT_CONFIG_VERSION
        ),
        defaults=defaults,
    )


@router.post("/complete")
async def complete_setup(
    payload: SetupCompleteRequest,
    admin: AdminUserDep,
    session: SessionDep,
    request: Request,
) -> SetupCompleteResponse:
    """Persist the safe defaults and mark first-run setup complete."""
    config = await instance_config.get_or_create_config(session)
    if config.setup_completed_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Setup is already complete",
        )
    version, values = instance_config.upgrade_payload(
        config.version, config.values
    )
    config.version = version
    config.values = {**values, **payload.defaults.model_dump()}
    config.setup_completed_at = utcnow()
    session.add(config)
    await log_action(
        session,
        action="setup.complete",
        actor_id=admin.id,
        target_type="instance_config",
        target_id=config.uuid,
        detail=payload.defaults.model_dump(),
        ip=request.client.host if request.client else None,
    )
    await session.commit()
    await session.refresh(config)
    status_payload = await setup_status(session)
    return SetupCompleteResponse(
        **status_payload.model_dump(),
        setup_completed_at=config.setup_completed_at,
    )
