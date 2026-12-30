"""Database models (SQLModel).

Importing every model module here keeps ``SQLModel.metadata`` complete
for Alembic and test table creation.
"""

from mailguardian.models.alert import SystemAlertState
from mailguardian.models.api_token import ApiToken
from mailguardian.models.audit import AuditLog
from mailguardian.models.domain import Domain, UserDomain
from mailguardian.models.domain_policy import DomainPolicy
from mailguardian.models.instance_config import InstanceConfig
from mailguardian.models.list_entry import ListEntry
from mailguardian.models.message import (
    Message,
    MessageHeader,
    MessageRblReport,
    MessageReceivedHop,
    MessageScanReport,
    MessageTransportEntry,
)
from mailguardian.models.node import Node
from mailguardian.models.node_command import NodeCommand
from mailguardian.models.notification import NotificationAttempt
from mailguardian.models.signal import (
    MessageSignal,
    MetricThresholds,
    SenderTrust,
)
from mailguardian.models.signin import SignInBaseline
from mailguardian.models.task import SchedulerTask
from mailguardian.models.user import (
    RecoveryCode,
    User,
    UserSession,
    WebauthnChallenge,
    WebauthnCredential,
)

__all__ = [
    "ApiToken",
    "AuditLog",
    "SystemAlertState",
    "Domain",
    "DomainPolicy",
    "InstanceConfig",
    "ListEntry",
    "Message",
    "MessageHeader",
    "MessageRblReport",
    "MessageReceivedHop",
    "MessageScanReport",
    "MessageSignal",
    "MessageTransportEntry",
    "MetricThresholds",
    "Node",
    "NodeCommand",
    "NotificationAttempt",
    "RecoveryCode",
    "SchedulerTask",
    "SenderTrust",
    "SignInBaseline",
    "User",
    "UserDomain",
    "UserSession",
    "WebauthnChallenge",
    "WebauthnCredential",
]
