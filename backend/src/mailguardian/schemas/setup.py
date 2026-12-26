"""Setup wizard API schemas (#241)."""

from datetime import datetime

from pydantic import BaseModel, Field


class SetupDefaults(BaseModel):
    """Safe first-run defaults confirmed by the setup wizard."""

    signals_enabled: bool = True
    geoip_enabled: bool = False
    outbound_enabled: bool = False


class SetupStatus(BaseModel):
    """Public first-run status: what the SPA setup wizard needs to know."""

    needs_bootstrap: bool
    requires_bootstrap_token: bool
    setup_completed: bool
    config_version: int
    defaults: SetupDefaults


class SetupCompleteRequest(BaseModel):
    """The wizard's safe-defaults confirmation."""

    defaults: SetupDefaults = Field(default_factory=SetupDefaults)


class SetupCompleteResponse(SetupStatus):
    """Post-completion status, including when setup finished."""

    setup_completed_at: datetime | None = None
