"""Statistics endpoints for the Dashboard (GLOSSARY: Dashboard, Verdict)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import and_, case, func
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, DomainScopeDep, GeoIPDep, SessionDep
from mailguardian.models import (
    Domain,
    Message,
    MessageScanReport,
    Node,
    User,
)
from mailguardian.schemas.stats import (
    CountryStats,
    DomainStats,
    HourPoint,
    StatsSummary,
    SymbolStats,
    VerdictBreakdown,
    VolumePoint,
)
from mailguardian.utils import utcnow

router = APIRouter(prefix="/stats", tags=["stats"])

VERDICT_BUCKETS = ("deliver", "quarantine", "reject", "add_header")


def _require_reports(scope: DomainScopeDep) -> DomainScopeDep:
    """Reports are for global and domain administrators (GLOSSARY: Domain
    admins see their own domains, never the fleet)."""
    if not scope.can_view_reports:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Reports require domain administrator access",
        )
    return scope


def _reports_condition(scope: DomainScopeDep):
    """The domain filter Reports run under; ``None`` means unrestricted."""
    if scope.unrestricted:
        return None
    return Message.domain_id.in_(scope.admin_ids)


def _hour_key(value: datetime) -> str:
    """The UTC hour bucket key for one timestamp.

    PostgreSQL returns tz-aware datetimes, SQLite naive ones; both are
    normalized to naive UTC so bucket keys match across dialects.
    """
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.replace(minute=0, second=0, microsecond=0).isoformat()


def _today_cutoff() -> datetime:
    return utcnow().replace(hour=0, minute=0, second=0, microsecond=0)


@router.get("/summary")
async def summary(_admin: AdminUserDep, session: SessionDep) -> StatsSummary:
    """Totals for the admin Dashboard."""
    today = _today_cutoff()

    async def count(model, *conditions) -> int:  # noqa: ANN001
        query = select(func.count()).select_from(model)
        for condition in conditions:
            query = query.where(condition)
        return (await session.exec(query)).one()

    return StatsSummary(
        messages_total=await count(Message),
        messages_today=await count(Message, Message.created_at >= today),
        quarantined_total=await count(Message, Message.verdict == "quarantine"),
        quarantined_today=await count(
            Message,
            Message.verdict == "quarantine",
            Message.created_at >= today,
        ),
        allow_listed_total=await count(Message, Message.allow_listed.is_(True)),
        block_listed_total=await count(Message, Message.block_listed.is_(True)),
        users_total=await count(User),
        domains_total=await count(Domain),
        nodes_total=await count(Node),
    )


def _empty_bucket() -> dict[str, int]:
    return {"total": 0, "deliver": 0, "quarantine": 0, "reject": 0, "add_header": 0, "other": 0}


@router.get("/volumes")
async def volumes(
    scope: DomainScopeDep,
    session: SessionDep,
    days: int = Query(default=7, ge=1, le=90),
) -> list[VolumePoint]:
    """Daily message volumes split by Verdict over the last N days.

    Bucketing happens in Python: SQLite has no date_trunc and PostgreSQL
    has no date(), so SQL-level truncation would not be dialect-neutral.
    """
    _require_reports(scope)
    cutoff = utcnow() - timedelta(days=days)
    query = select(Message.created_at, Message.verdict).where(Message.created_at >= cutoff)
    condition = _reports_condition(scope)
    if condition is not None:
        query = query.where(condition)
    rows = await session.exec(query)
    buckets: dict[str, dict[str, int]] = {}
    for created_at, verdict in rows.all():
        date = created_at.date().isoformat()
        bucket = buckets.setdefault(date, _empty_bucket())
        bucket["total"] += 1
        bucket[verdict if verdict in VERDICT_BUCKETS else "other"] += 1

    points = []
    now = utcnow()
    for offset in range(days - 1, -1, -1):
        date = (now - timedelta(days=offset)).date().isoformat()
        bucket = buckets.get(date, _empty_bucket())
        points.append(VolumePoint(date=date, **bucket))
    return points


@router.get("/hourly")
async def hourly(
    _admin: AdminUserDep,
    session: SessionDep,
    hours: int = Query(default=24, ge=1, le=168),
) -> list[HourPoint]:
    """Messages processed per hour over the last N hours.

    Bucketing happens in Python for the same dialect-neutrality the
    daily volumes endpoint has.
    """
    cutoff = utcnow() - timedelta(hours=hours)
    rows = await session.exec(
        select(Message.received_at).where(Message.received_at >= cutoff)
    )
    buckets: dict[str, int] = {}
    for received_at in rows.all():
        key = _hour_key(received_at)
        buckets[key] = buckets.get(key, 0) + 1

    now = utcnow()
    points = []
    for offset in range(hours - 1, -1, -1):
        hour = _hour_key(now - timedelta(hours=offset))
        points.append(HourPoint(hour=hour, total=buckets.get(hour, 0)))
    return points


@router.get("/verdicts")
async def verdicts(
    scope: DomainScopeDep,
    session: SessionDep,
    days: int = Query(default=7, ge=1, le=90),
) -> list[VerdictBreakdown]:
    """Verdict breakdown over the last N days."""
    _require_reports(scope)
    cutoff = utcnow() - timedelta(days=days)
    query = (
        select(Message.verdict, func.count())
        .where(Message.created_at >= cutoff)
        .group_by(Message.verdict)
    )
    condition = _reports_condition(scope)
    if condition is not None:
        query = query.where(condition)
    rows = await session.exec(query)
    return [VerdictBreakdown(verdict=verdict, count=total) for verdict, total in rows.all()]


@router.get("/domains")
async def by_domain(
    scope: DomainScopeDep,
    session: SessionDep,
    days: int = Query(default=7, ge=1, le=90),
) -> list[DomainStats]:
    """Per-domain message volume and quarantine counts over the last N days."""
    _require_reports(scope)
    cutoff = utcnow() - timedelta(days=days)
    query = select(
        Domain.uuid,
        Domain.name,
        func.count(Message.id),
        func.sum(case((Message.verdict == "quarantine", 1), else_=0)),
    ).join(
        Message,
        and_(Message.domain_id == Domain.id, Message.created_at >= cutoff),
        isouter=True,
    )
    if not scope.unrestricted:
        query = query.where(Domain.id.in_(scope.admin_ids))
    rows = await session.exec(
        query.group_by(Domain.uuid, Domain.name).order_by(Domain.name)  # type: ignore[attr-defined]
    )
    return [
        DomainStats(
            domain_uuid=domain_uuid,
            domain_name=domain_name,
            total=total or 0,
            quarantined=int(quarantined or 0),
        )
        for domain_uuid, domain_name, total, quarantined in rows.all()
    ]


@router.get("/countries")
async def countries(
    scope: DomainScopeDep,
    session: SessionDep,
    geoip: GeoIPDep,
    days: int = Query(default=7, ge=1, le=90),
    limit: int = Query(default=10, ge=1, le=50),
) -> list[CountryStats]:
    """Where mail came from: top sender countries over the window (#235).

    The heaviest client IPs are grouped in SQL, then resolved to
    countries through the local GeoIP database and aggregated. Without
    the feature the endpoint answers empty rather than guessing.
    """
    _require_reports(scope)
    if not (geoip.enabled and geoip.available):
        return []
    cutoff = utcnow() - timedelta(days=days)
    query = (
        select(Message.client_ip, func.count())
        .where(Message.created_at >= cutoff)
        .where(Message.client_ip.is_not(None))
        .group_by(Message.client_ip)
        .order_by(func.count().desc())  # type: ignore[attr-defined]
        .limit(500)
    )
    condition = _reports_condition(scope)
    if condition is not None:
        query = query.where(condition)
    rows = await session.exec(query)
    totals: dict[str, int] = {}
    for client_ip, count in rows.all():
        country = geoip.country(client_ip)
        if country:
            totals[country] = totals.get(country, 0) + int(count)
    ranked = sorted(totals.items(), key=lambda item: (-item[1], item[0]))[:limit]
    return [CountryStats(country=country, count=count) for country, count in ranked]


@router.get("/symbols")
async def symbol_breakdown(
    scope: DomainScopeDep,
    session: SessionDep,
    days: int = Query(default=7, ge=1, le=90),
    domain_uuid: UUID | None = None,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[SymbolStats]:
    """Which symbols drove the Verdicts over the window.

    The verdict-reason breakdown (ROADMAP Phase 2): the symbols that
    matched most often and contributed the most score.
    """
    _require_reports(scope)
    cutoff = utcnow() - timedelta(days=days)
    query = (
        select(
            MessageScanReport.symbol,
            func.count(),
            func.sum(MessageScanReport.score),
        )
        .join(Message, Message.id == MessageScanReport.message_id)
        .where(Message.created_at >= cutoff)
    )
    condition = _reports_condition(scope)
    if condition is not None:
        query = query.where(condition)
    if domain_uuid is not None:
        domain = (
            await session.exec(select(Domain).where(Domain.uuid == domain_uuid))
        ).first()
        if domain is None or not scope.administrates(domain.id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found"
            )
        query = query.where(Message.domain_id == domain.id)
    query = (
        query.group_by(MessageScanReport.symbol)
        .order_by(func.count().desc(), MessageScanReport.symbol)  # type: ignore[attr-defined]
        .limit(limit)
    )
    rows = await session.exec(query)
    return [
        SymbolStats(symbol=symbol, count=int(count), total_score=float(total or 0.0))
        for symbol, count, total in rows.all()
    ]
