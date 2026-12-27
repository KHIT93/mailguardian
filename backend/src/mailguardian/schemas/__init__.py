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
from mailguardian.schemas.dashboard import (
    QueueActionResult,
    QueueEntry,
    QueuePage,
    QueueRecipient,
    ServiceStatus,
    SystemStatus,
)
from mailguardian.schemas.domain import (
    DomainCreate,
    DomainMemberCreate,
    DomainMemberRead,
    DomainRead,
    DomainUpdate,
)
from mailguardian.schemas.domain_policy import DomainPolicyRead, DomainPolicyUpsert
from mailguardian.schemas.health import Health
from mailguardian.schemas.list_entry import ListEntryCreate, ListEntryRead
from mailguardian.schemas.message import (
    MessageDetail,
    MessageHeaderRead,
    MessagePage,
    MessagePreview,
    MessageRblRead,
    MessageRead,
    MessageReceivedHopRead,
    MessageScanReportRead,
    MessageTransportRead,
)
from mailguardian.schemas.node import NodeCreate, NodeRead
from mailguardian.schemas.stats import (
    DomainStats,
    HourPoint,
    StatsSummary,
    SymbolStats,
    VerdictBreakdown,
    VolumePoint,
)
from mailguardian.schemas.symbol import (
    MetricRead,
    MetricThreshold,
    SymbolGroup,
    SymbolRule,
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
    "DomainPolicyRead",
    "DomainPolicyUpsert",
    "DomainRead",
    "DomainStats",
    "DomainUpdate",
    "Health",
    "HourPoint",
    "ListEntryCreate",
    "ListEntryRead",
    "LoginRequest",
    "MeResponse",
    "MessageDetail",
    "MessageHeaderRead",
    "MessagePage",
    "MessagePreview",
    "MessageRblRead",
    "MessageRead",
    "MessageReceivedHopRead",
    "MessageScanReportRead",
    "MessageTransportRead",
    "MetricRead",
    "MetricThreshold",
    "NodeCreate",
    "NodeRead",
    "PasskeyFinishRequest",
    "PasskeyLoginBeginRequest",
    "PasskeyRead",
    "QueueActionResult",
    "QueueEntry",
    "QueuePage",
    "QueueRecipient",
    "RecoveryCodesResponse",
    "RegenerateRecoveryRequest",
    "SchedulerTaskCreate",
    "SchedulerTaskRead",
    "SchedulerTaskUpdate",
    "ServiceStatus",
    "StatsSummary",
    "SymbolGroup",
    "SymbolStats",
    "SymbolRule",
    "SystemStatus",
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
