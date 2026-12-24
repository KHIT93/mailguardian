"""Allow/block list API schemas (GLOSSARY: Allow List / Block List)."""

import ipaddress
import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from mailguardian.schemas.domain import DOMAIN_NAME_PATTERN

SENDER_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
HOST_PATTERN = r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$"


class ListEntryCreate(BaseModel):
    """Registering a sender, host or domain on the allow or block list."""

    kind: Literal["allow", "block"]
    entry_type: Literal["sender", "host", "domain"]
    value: str
    domain_uuid: UUID | None = None
    note: str | None = None

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: str, info) -> str:  # noqa: ANN001
        value = value.strip().lower()
        entry_type = info.data.get("entry_type")
        if entry_type == "sender" and not re.match(SENDER_PATTERN, value):
            raise ValueError("Sender must be an email address")
        if entry_type == "host":
            try:
                ipaddress.ip_address(value)
            except ValueError:
                if not re.match(HOST_PATTERN, value):
                    raise ValueError("Host must be a hostname or IP address") from None
        if entry_type == "domain" and not re.match(DOMAIN_NAME_PATTERN, value):
            raise ValueError("Domain must be a valid domain name")
        return value


class ListEntryRead(BaseModel):
    """A list entry as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    kind: str
    entry_type: str
    value: str
    note: str | None
    created_by: int | None
    created_at: datetime
    # Which domain the entry applies to; None means global.
    domain_uuid: UUID | None = None
    domain_name: str | None = None

    @classmethod
    def from_entry(cls, entry, domain=None) -> "ListEntryRead":  # noqa: ANN001
        """Build the read model, resolving the domain context."""
        data = {
            field: getattr(entry, field)
            for field in cls.model_fields
            if field not in ("domain_uuid", "domain_name")
        }
        if domain is not None:
            data["domain_uuid"] = domain.uuid
            data["domain_name"] = domain.name
        return cls(**data)
