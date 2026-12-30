"""Domain Policy endpoints (GLOSSARY: Domain Policy, Threshold).

Every mutation re-renders the live policy data: the policy is committed
to the database first, then synced into the Redis settings blobs
Rspamd's settings_redis handler reads per message — applied live, no
restarts.
"""

import uuid as uuidlib

from fastapi import APIRouter, HTTPException, status
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, RedisClientDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.models import Domain, DomainPolicy
from mailguardian.schemas.domain_policy import DomainPolicyRead, DomainPolicyUpsert
from mailguardian.services import policy

router = APIRouter(prefix="/domain-policies", tags=["policies"])


async def _domain_or_404(session: SessionDep, domain_uuid: uuidlib.UUID) -> Domain:
    domain = (
        await session.exec(select(Domain).where(Domain.uuid == domain_uuid))
    ).first()
    if domain is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found"
        )
    return domain


def _read(policy: DomainPolicy, domain: Domain) -> DomainPolicyRead:
    return DomainPolicyRead(
        domain_uuid=domain.uuid,
        domain_name=domain.name,
        reject_score=policy.reject_score,
        add_header_score=policy.add_header_score,
        quarantine_score=policy.quarantine_score,
        greylist_score=policy.greylist_score,
        quarantine_retention_days=policy.quarantine_retention_days,
        digest_frequency=policy.digest_frequency,
        symbol_scores=policy.symbol_scores,
        updated_at=policy.updated_at,
    )


def _audit_detail(payload: DomainPolicyUpsert) -> dict:
    return {
        "reject_score": payload.reject_score,
        "add_header_score": payload.add_header_score,
        "quarantine_score": payload.quarantine_score,
        "greylist_score": payload.greylist_score,
        "quarantine_retention_days": payload.quarantine_retention_days,
        "digest_frequency": payload.digest_frequency,
        "symbol_scores": payload.symbol_scores,
    }


@router.get("")
async def list_policies(
    _admin: AdminUserDep, session: SessionDep
) -> list[DomainPolicyRead]:
    """Every domain policy, by domain name."""
    rows = await session.exec(
        select(DomainPolicy, Domain)
        .join(Domain, Domain.id == DomainPolicy.domain_id)
        .order_by(Domain.name)  # type: ignore[attr-defined]
    )
    return [_read(policy, domain) for policy, domain in rows.all()]


@router.get("/{domain_uuid}")
async def get_policy(
    domain_uuid: uuidlib.UUID, _admin: AdminUserDep, session: SessionDep
) -> DomainPolicyRead:
    """One domain's policy; 404 when the domain inherits the defaults."""
    domain = await _domain_or_404(session, domain_uuid)
    policy_row = (
        await session.exec(
            select(DomainPolicy).where(DomainPolicy.domain_id == domain.id)
        )
    ).first()
    if policy_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This domain has no policy; it inherits the defaults",
        )
    return _read(policy_row, domain)


@router.put("/{domain_uuid}")
async def upsert_policy(
    domain_uuid: uuidlib.UUID,
    payload: DomainPolicyUpsert,
    admin: AdminUserDep,
    session: SessionDep,
    redis: RedisClientDep,
) -> DomainPolicyRead:
    """Set or replace one domain's policy (thresholds, symbol weights)."""
    domain = await _domain_or_404(session, domain_uuid)
    policy_row = (
        await session.exec(
            select(DomainPolicy).where(DomainPolicy.domain_id == domain.id)
        )
    ).first()
    if policy_row is None:
        policy_row = DomainPolicy(domain_id=domain.id)
        session.add(policy_row)
    policy_row.reject_score = payload.reject_score
    policy_row.add_header_score = payload.add_header_score
    policy_row.quarantine_score = payload.quarantine_score
    policy_row.greylist_score = payload.greylist_score
    policy_row.quarantine_retention_days = payload.quarantine_retention_days
    policy_row.digest_frequency = payload.digest_frequency
    policy_row.symbol_scores = payload.symbol_scores
    session.add(policy_row)
    await log_action(
        session,
        action="domain.policy_updated",
        actor_id=admin.id,
        target_type="domain",
        target_id=domain.uuid,
        detail=_audit_detail(payload),
    )
    await session.commit()
    await session.refresh(policy_row)
    # The DB row is the record of truth; render it into the live maps.
    await policy.best_effort_sync(session, redis)
    return _read(policy_row, domain)


@router.delete("/{domain_uuid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_policy(
    domain_uuid: uuidlib.UUID,
    admin: AdminUserDep,
    session: SessionDep,
    redis: RedisClientDep,
) -> None:
    """Clear a domain's policy; its Verdicts inherit the defaults again."""
    domain = await _domain_or_404(session, domain_uuid)
    policy_row = (
        await session.exec(
            select(DomainPolicy).where(DomainPolicy.domain_id == domain.id)
        )
    ).first()
    if policy_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This domain has no policy",
        )
    await log_action(
        session,
        action="domain.policy_deleted",
        actor_id=admin.id,
        target_type="domain",
        target_id=domain.uuid,
    )
    await session.delete(policy_row)
    await session.commit()
    await policy.best_effort_sync(session, redis)
