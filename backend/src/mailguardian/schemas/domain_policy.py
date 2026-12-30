"""Domain Policy API schemas (GLOSSARY: Domain Policy, Threshold)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DomainPolicyUpsert(BaseModel):
    """Set or replace one domain's policy; None inherits the global value."""

    reject_score: float | None = None
    add_header_score: float | None = None
    quarantine_score: float | None = None
    greylist_score: float | None = None
    symbol_scores: dict[str, float] = {}
    # Quarantine retention override in days (#268); None inherits the
    # global retention. 0 keeps held mail forever.
    quarantine_retention_days: int | None = Field(default=None, ge=0, le=3650)
    # Digest frequency override for this domain's users (#269):
    # daily, weekly or off; None inherits the instance default.
    digest_frequency: Literal["daily", "weekly", "off"] | None = None

    @field_validator("symbol_scores")
    @classmethod
    def validate_symbols(cls, value: dict[str, float]) -> dict[str, float]:
        cleaned = {name.strip(): weight for name, weight in value.items()}
        for name in cleaned:
            if not name:
                raise ValueError("Symbol names must not be empty")
        return cleaned


class DomainPolicyRead(BaseModel):
    """A domain's policy, with the domain it tunes."""

    model_config = ConfigDict(from_attributes=True)

    domain_uuid: UUID
    domain_name: str
    reject_score: float | None
    add_header_score: float | None
    quarantine_score: float | None
    greylist_score: float | None
    quarantine_retention_days: int | None
    digest_frequency: str | None
    symbol_scores: dict[str, float]
    updated_at: datetime
