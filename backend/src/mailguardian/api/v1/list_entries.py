"""Allow/block list endpoints (GLOSSARY: Allow List / Block List)."""

import uuid as uuidlib

from fastapi import APIRouter, HTTPException, status
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.models import Domain, ListEntry
from mailguardian.schemas.list_entry import ListEntryCreate, ListEntryRead

router = APIRouter(prefix="/list-entries", tags=["lists"])


@router.get("")
async def list_entries(
    _admin: AdminUserDep,
    session: SessionDep,
    kind: str | None = None,
    entry_type: str | None = None,
    domain_uuid: uuidlib.UUID | None = None,
) -> list[ListEntryRead]:
    """List allow/block entries, optionally filtered."""
    query = select(ListEntry).order_by(ListEntry.id)  # type: ignore[attr-defined]
    if kind is not None:
        query = query.where(ListEntry.kind == kind)
    if entry_type is not None:
        query = query.where(ListEntry.entry_type == entry_type)
    if domain_uuid is not None:
        domain = (
            await session.exec(select(Domain).where(Domain.uuid == domain_uuid))
        ).first()
        if domain is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found"
            )
        query = query.where(ListEntry.domain_id == domain.id)
    entries = (await session.exec(query)).all()
    return [ListEntryRead.model_validate(e) for e in entries]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_list_entry(
    payload: ListEntryCreate, admin: AdminUserDep, session: SessionDep
) -> ListEntryRead:
    """Register a sender, host or domain on the allow or block list."""
    domain_id: int | None = None
    if payload.domain_uuid is not None:
        domain = (
            await session.exec(select(Domain).where(Domain.uuid == payload.domain_uuid))
        ).first()
        if domain is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found"
            )
        domain_id = domain.id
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
        created_by=admin.id,
    )
    session.add(entry)
    await log_action(
        session,
        action="list.entry_created",
        actor_id=admin.id,
        target_type="list_entry",
        target_id=entry.uuid,
        detail={"kind": entry.kind, "entry_type": entry.entry_type, "value": entry.value},
    )
    await session.commit()
    await session.refresh(entry)
    return ListEntryRead.model_validate(entry)


@router.delete("/{entry_uuid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_list_entry(
    entry_uuid: uuidlib.UUID, admin: AdminUserDep, session: SessionDep
) -> None:
    """Remove an allow/block entry."""
    entry = (
        await session.exec(select(ListEntry).where(ListEntry.uuid == entry_uuid))
    ).first()
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="List entry not found"
        )
    await log_action(
        session,
        action="list.entry_deleted",
        actor_id=admin.id,
        target_type="list_entry",
        target_id=entry.uuid,
        detail={"kind": entry.kind, "entry_type": entry.entry_type, "value": entry.value},
    )
    await session.delete(entry)
    await session.commit()
