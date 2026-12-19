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
from mailguardian.schemas.domain import (
    DomainCreate,
    DomainMemberCreate,
    DomainMemberRead,
    DomainRead,
    DomainUpdate,
)
from mailguardian.schemas.health import Health
from mailguardian.schemas.node import NodeCreate, NodeRead
from mailguardian.schemas.user import UserCreate, UserRead, UserUpdate

__all__ = [
    "BootstrapRequest",
    "DomainCreate",
    "DomainMemberCreate",
    "DomainMemberRead",
    "DomainRead",
    "DomainUpdate",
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
    "UserCreate",
    "UserDomainRead",
    "UserRead",
    "UserUpdate",
]
