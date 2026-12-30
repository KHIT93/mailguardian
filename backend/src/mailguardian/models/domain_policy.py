"""Domain policy: per-domain tuning of the metric (GLOSSARY: Domain
Policy, Threshold).

Rspamd owns the Verdict; a Domain Policy adjusts, per recipient domain,
the thresholds that separate two Verdicts and the weight individual
symbols contribute. The policy service renders each policy into a
Redis settings blob that Rspamd's ``settings_redis`` handler reads per
message — live, no restarts.
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class DomainPolicy(SQLModel, table=True):
    """Per-domain tuning of metric thresholds and symbol weights."""

    __tablename__ = "domain_policies"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    domain_id: int = Field(foreign_key="domains.id", index=True, unique=True)
    # Verdict thresholds within the metric; None inherits the global one.
    reject_score: float | None = None
    add_header_score: float | None = None
    quarantine_score: float | None = None
    greylist_score: float | None = None
    # Quarantine retention override in days (#268); None inherits the
    # instance's global retention. 0 keeps held mail forever.
    quarantine_retention_days: int | None = None
    # Digest frequency override for this domain's users (#269):
    # "daily" | "weekly" | "off"; None inherits the instance default.
    digest_frequency: str | None = None
    # Symbol weight overrides applied for this domain: {symbol: weight}.
    symbol_scores: dict[str, float] = Field(default_factory=dict, sa_type=JSON)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"onupdate": utcnow},
    )
