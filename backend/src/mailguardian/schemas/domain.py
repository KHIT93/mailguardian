"""Domain API schemas."""

import ipaddress
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from mailguardian.schemas.user import UserRead

# At least two labels: example.org, mail.example.org
DOMAIN_NAME_PATTERN = r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$"


class DomainCreate(BaseModel):
    """Administrator creating a mail domain."""

    name: str
    outbound_enabled: bool = False
    allowed_outbound_ips: list[str] = []

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = value.strip().lower()
        return value

    @field_validator("allowed_outbound_ips")
    @classmethod
    def validate_ips(cls, value: list[str]) -> list[str]:
        for ip in value:
            try:
                ipaddress.ip_address(ip)
            except ValueError as exc:
                raise ValueError(f"Invalid IP address: {ip}") from exc
        return value


class DomainUpdate(BaseModel):
    """Administrator updating a mail domain."""

    name: str | None = None
    outbound_enabled: bool | None = None
    allowed_outbound_ips: list[str] | None = None

    @field_validator("allowed_outbound_ips")
    @classmethod
    def validate_ips(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return value
        for ip in value:
            try:
                ipaddress.ip_address(ip)
            except ValueError as exc:
                raise ValueError(f"Invalid IP address: {ip}") from exc
        return value


class DomainRead(BaseModel):
    """Domain representation returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    name: str
    outbound_enabled: bool
    allowed_outbound_ips: list[str]
    created_at: datetime
    updated_at: datetime


class DomainMemberCreate(BaseModel):
    """Assigning a user to a domain, optionally as its administrator."""

    user_uuid: UUID
    is_admin: bool = False


class DomainMemberRead(BaseModel):
    """A domain membership."""

    user: UserRead
    is_admin: bool
