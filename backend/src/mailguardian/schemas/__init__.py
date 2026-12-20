"""API schemas (request/response models)."""

from mailguardian.schemas.audit import AuditLogRead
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
from mailguardian.schemas.list_entry import ListEntryCreate, ListEntryRead
from mailguardian.schemas.message import (
    MessageDetail,
    MessageHeaderRead,
    MessagePage,
    MessagePreview,
    MessageRblRead,
    MessageRead,
    MessageScanReportRead,
    MessageTransportRead,
)
from mailguardian.schemas.node import NodeCreate, NodeRead
from mailguardian.schemas.stats import (
    DomainStats,
    StatsSummary,
    VerdictBreakdown,
    VolumePoint,
)
from mailguardian.schemas.task import (
    SchedulerTaskCreate,
    SchedulerTaskRead,
    SchedulerTaskUpdate,
)
from mailguardian.schemas.user import UserCreate, UserRead, UserUpdate

__all__ = [
    "AuditLogRead",
    "BootstrapRequest",
    "DomainCreate",
    "DomainMemberCreate",
    "DomainMemberRead",
    "DomainRead",
    "DomainStats",
    "DomainUpdate",
    "Health",
    "ListEntryCreate",
    "ListEntryRead",
    "LoginRequest",
    "MessageDetail",
    "MessageHeaderRead",
    "MessagePage",
    "MessagePreview",
    "MessageRblRead",
    "MessageRead",
    "MessageScanReportRead",
    "MessageTransportRead",
    "MeResponse",
    "NodeCreate",
    "NodeRead",
    "PasskeyFinishRequest",
    "PasskeyLoginBeginRequest",
    "PasskeyRead",
    "RecoveryCodesResponse",
    "RegenerateRecoveryRequest",
    "SchedulerTaskCreate",
    "SchedulerTaskRead",
    "SchedulerTaskUpdate",
    "StatsSummary",
    "TokenResponse",
    "TotpRegisterResponse",
    "TotpVerifyRequest",
    "UpdateProfileRequest",
    "UserCreate",
    "UserDomainRead",
    "UserRead",
    "UserUpdate",
    "VerdictBreakdown",
    "VolumePoint",
]
