"""Scheduler endpoints."""

import uuid as uuidlib

from fastapi import APIRouter, HTTPException, status
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.models import SchedulerTask
from mailguardian.scheduler import handlers
from mailguardian.schemas.task import (
    SchedulerOffsetUpdate,
    SchedulerTaskCreate,
    SchedulerTaskRead,
    SchedulerTaskUpdate,
)
from mailguardian.utils import utcnow

router = APIRouter(prefix="/scheduler", tags=["scheduler"])

# Only the log-ingestion tasks carry a byte offset in their payload.
LOG_INGEST_TASKS = ("postfix.log_ingest", "rspamd.log_ingest")


async def _get_task_or_404(
    session: SessionDep, task_uuid: uuidlib.UUID
) -> SchedulerTask:
    task = (
        await session.exec(select(SchedulerTask).where(SchedulerTask.uuid == task_uuid))
    ).first()
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )
    return task


@router.get("")
async def list_tasks(_admin: AdminUserDep, session: SessionDep) -> list[SchedulerTaskRead]:
    """List scheduled tasks with their last outcome."""
    tasks = (await session.exec(select(SchedulerTask).order_by(SchedulerTask.id))).all()  # type: ignore[attr-defined]
    return [SchedulerTaskRead.model_validate(t) for t in tasks]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_task(
    payload: SchedulerTaskCreate, admin: AdminUserDep, session: SessionDep
) -> SchedulerTaskRead:
    """Schedule a registered handler."""
    if payload.name not in handlers:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown task '{payload.name}'; known: {sorted(handlers)}",
        )
    existing = (
        await session.exec(select(SchedulerTask).where(SchedulerTask.name == payload.name))
    ).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A task with this name already exists",
        )
    task = SchedulerTask(
        name=payload.name,
        interval_seconds=payload.interval_seconds,
        payload=payload.payload,
    )
    session.add(task)
    await log_action(
        session,
        action="scheduler.task_created",
        actor_id=admin.id,
        target_type="scheduler_task",
        target_id=task.uuid,
        detail={"name": task.name, "interval_seconds": task.interval_seconds},
    )
    await session.commit()
    await session.refresh(task)
    return SchedulerTaskRead.model_validate(task)


@router.patch("/{task_uuid}")
async def update_task(
    task_uuid: uuidlib.UUID,
    payload: SchedulerTaskUpdate,
    admin: AdminUserDep,
    session: SessionDep,
) -> SchedulerTaskRead:
    """Toggle or reschedule a task."""
    task = await _get_task_or_404(session, task_uuid)
    if payload.enabled is not None:
        task.enabled = payload.enabled
    if payload.interval_seconds is not None:
        task.interval_seconds = payload.interval_seconds
    session.add(task)
    await log_action(
        session,
        action="scheduler.task_updated",
        actor_id=admin.id,
        target_type="scheduler_task",
        target_id=task.uuid,
    )
    await session.commit()
    await session.refresh(task)
    return SchedulerTaskRead.model_validate(task)


@router.post("/{task_uuid}/run", status_code=status.HTTP_202_ACCEPTED)
async def trigger_task(
    task_uuid: uuidlib.UUID, _admin: AdminUserDep, session: SessionDep
) -> dict[str, str]:
    """Mark a task due now; the runner picks it up on its next tick."""
    task = await _get_task_or_404(session, task_uuid)
    task.next_run_at = utcnow()
    session.add(task)
    await session.commit()
    return {"status": "scheduled"}


@router.put("/{task_uuid}/offset")
async def set_task_offset(
    task_uuid: uuidlib.UUID,
    payload: SchedulerOffsetUpdate,
    admin: AdminUserDep,
    session: SessionDep,
) -> SchedulerTaskRead:
    """Set a log-ingestion task's byte offset for backfill or replay.

    The task becomes due immediately so the next runner tick picks the
    new offset up; the change is audited with both values.
    """
    task = await _get_task_or_404(session, task_uuid)
    if task.name not in LOG_INGEST_TASKS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Offsets apply only to log-ingestion tasks",
        )
    previous = task.payload.get("offset")
    task.payload = {**task.payload, "offset": payload.offset}
    task.next_run_at = utcnow()
    session.add(task)
    await log_action(
        session,
        action="scheduler.offset_updated",
        actor_id=admin.id,
        target_type="scheduler_task",
        target_id=task.uuid,
        detail={
            "name": task.name,
            "from": previous,
            "to": payload.offset,
        },
    )
    await session.commit()
    await session.refresh(task)
    return SchedulerTaskRead.model_validate(task)
