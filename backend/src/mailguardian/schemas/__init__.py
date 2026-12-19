"""API schemas (request/response models)."""

from mailguardian.schemas.auth import (
    BootstrapRequest,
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
from mailguardian.schemas.health import Health
from mailguardian.schemas.node import NodeCreate, NodeRead
from mailguardian.schemas.user import UserRead

__all__ = [
    "BootstrapRequest",
    "Health",
    "LoginRequest",
    "MeResponse",
    "NodeCreate",
    "NodeRead",
    "PasskeyFinishRequest",
    "PasskeyLoginBeginRequest",
    "PasskeyRead",
    "RecoveryCodesResponse",
    "RegenerateRecoveryRequest",
    "TokenResponse",
    "TotpRegisterResponse",
    "TotpVerifyRequest",
    "UpdateProfileRequest",
    "UserDomainRead",
    "UserRead",
]
