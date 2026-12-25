"""Statistics API schemas."""

import uuid

from pydantic import BaseModel


class StatsSummary(BaseModel):
    """System-wide totals for the Dashboard."""

    messages_total: int
    messages_today: int
    quarantined_total: int
    quarantined_today: int
    allow_listed_total: int
    block_listed_total: int
    users_total: int
    domains_total: int
    nodes_total: int


class VolumePoint(BaseModel):
    """One day of processed-mail volume, split by Verdict."""

    date: str  # YYYY-MM-DD (UTC)
    total: int
    deliver: int
    quarantine: int
    reject: int
    add_header: int
    other: int


class HourPoint(BaseModel):
    """One hour of processed-mail volume (Dashboard realtime view)."""

    hour: str  # ISO hour (UTC)
    total: int


class VerdictBreakdown(BaseModel):
    """How many messages received a given Verdict."""

    verdict: str | None
    count: int


class DomainStats(BaseModel):
    """Per-domain message volume over a time window."""

    domain_uuid: uuid.UUID
    domain_name: str
    total: int
    quarantined: int


class SymbolStats(BaseModel):
    """Which symbols drove Verdicts over a window (verdict reasons)."""

    symbol: str
    count: int
    total_score: float


class CountryStats(BaseModel):
    """Where mail came from over a window (#235, local GeoIP lookups)."""

    country: str
    count: int
