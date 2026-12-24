"""Allow/block list endpoints (GLOSSARY: Allow List / Block List).

Every mutation re-renders the live policy maps: the entry is committed
to the database first, then synced into the Redis hashes Rspamd's
multimap rules enforce — applied live, no Postfix restarts.

Members read the global entries plus their own domains'; writing
policy is limited to global and domain administrators (#252).
"""

import uuid as uuidlib

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import or_
from sqlmodel import select

from mailguardian.api.deps import (
    CurrentUserDep,
    DomainScope,
    DomainScopeDep,
    RedisClientDep,
    SessionDep,
)
from mailguardian.audit import log_action
from mailguardian.models import Domain, ListEntry
from mailguardian.schemas.list_entry import ListEntryCreate, ListEntryRead
from mailguardian.services import policy

router = APIRouter(prefix="/list-entries", tags=["lists"])


def _visible_condition(scope: DomainScope):
    """What a caller may see: global entries always, domain entries when
    the domain is theirs."""
    if scope.unrestricted:
        return None
    return or_(
        ListEntry.domain_id.is_(None),
        ListEntry.domain_id.in_(scope.member_ids),
    )


async def _writable_domain_id(
    scope: DomainScope, session: SessionDep, domain_uuid: uuidlib.UUID | None
) -> int | None:
    """Resolve the target domain for a mutation, enforcing the caller's
    policy reach. Returns None for a global entry (global admins only)."""
    if domain_uuid is None:
        if not scope.unrestricted:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Global entries require administrator access",
            )
        return None
    domain = (
        await session.exec(select(Domain).where(Domain.uuid == domain_uuid))
    ).first()
    if domain is None or not scope.administrates(domain.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found"
        )
    return domain.id


@router.get("")
async def list_entries(
    scope: DomainScopeDep,
    session: SessionDep,
    kind: str | None = None,
    entry_type: str | None = None,
    domain_uuid: uuidlib.UUID | None = None,
) -> list[ListEntryRead]:
    """List allow/block entries, optionally filtered.

    Non-admins see the global entries plus their own domains'. Each
    entry carries its domain context (None means global).
    """
    query = (
        select(ListEntry, Domain)
        .join(Domain, Domain.id == ListEntry.domain_id, isouter=True)  # type: ignore[call-overload]
        .order_by(ListEntry.id)  # type: ignore[attr-defined]
    )
    if kind is not None:
        query = query.where(ListEntry.kind == kind)
    if entry_type is not None:
        query = query.where(ListEntry.entry_type == entry_type)
    if domain_uuid is not None:
        domain = (
            await session.exec(select(Domain).where(Domain.uuid == domain_uuid))
        ).first()
        if domain is None or not scope.allows(domain.id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found"
            )
        query = query.where(ListEntry.domain_id == domain.id)
    else:
        condition = _visible_condition(scope)
        if condition is not None:
            query = query.where(condition)
    rows = (await session.exec(query)).all()
    return [ListEntryRead.from_entry(entry, domain) for entry, domain in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_list_entry(
    payload: ListEntryCreate,
    actor: CurrentUserDep,
    scope: DomainScopeDep,
    session: SessionDep,
    redis: RedisClientDep,
) -> ListEntryRead:
    """Register a sender, host or domain on the allow or block list."""
    domain_id = await _writable_domain_id(scope, session, payload.domain_uuid)
    duplicate_query = (
        select(ListEntry)
        .where(ListEntry.kind == payload.kind)
        .where(ListEntry.entry_type == payload.entry_type)
        .where(ListEntry.value == payload.value)
    )
    if domain_id is None:
        duplicate_query = duplicate_query.where(ListEntry.domain_id.is_(None))
    else:
        duplicate_query = duplicate_query.where(ListEntry.domain_id == domain_id)
    duplicate = (await session.exec(duplicate_query)).first()
    if duplicate is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This entry already exists",
        )
    entry = ListEntry(
        kind=payload.kind,
        entry_type=payload.entry_type,
        value=payload.value,
        domain_id=domain_id,
        note=payload.note,
        created_by=actor.id,
    )
    session.add(entry)
    await log_action(
        session,
        action="list.entry_created",
        actor_id=actor.id,
        target_type="list_entry",
        target_id=entry.uuid,
        detail={"kind": entry.kind, "entry_type": entry.entry_type, "value": entry.value},
    )
    await session.commit()
    await session.refresh(entry)
    # The DB row is the record of truth; render it into the live maps.
    await policy.best_effort_sync(session, redis)
    domain = None
    if domain_id is not None:
        domain = (
            await session.exec(select(Domain).where(Domain.id == domain_id))
        ).first()
    return ListEntryRead.from_entry(entry, domain)


@router.delete("/{entry_uuid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_list_entry(
    entry_uuid: uuidlib.UUID,
    actor: CurrentUserDep,
    scope: DomainScopeDep,
    session: SessionDep,
    redis: RedisClientDep,
) -> None:
    """Remove an allow/block entry."""
    entry = (
        await session.exec(select(ListEntry).where(ListEntry.uuid == entry_uuid))
    ).first()
    if entry is None or not scope.administrates(entry.domain_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="List entry not found"
        )
    await log_action(
        session,
        action="list.entry_deleted",
        actor_id=actor.id,
        target_type="list_entry",
        target_id=entry.uuid,
        detail={"kind": entry.kind, "entry_type": entry.entry_type, "value": entry.value},
    )
    await session.delete(entry)
    await session.commit()
    await policy.best_effort_sync(session, redis)
