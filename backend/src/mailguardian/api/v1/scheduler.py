"""Scheduler endpoints."""

from fastapi import APIRouter, HTTPException, status
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.models import SchedulerTask
from mailguardian.scheduler import handlers
from mailguardian.schemas.task import (
    SchedulerTaskCreate,
    SchedulerTaskRead,
    SchedulerTaskUpdate,
)

router = APIRouter(prefix="/scheduler", tags=["scheduler"])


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
        target_id=task.id,
        detail={"name": task.name, "interval_seconds": task.interval_seconds},
    )
    await session.commit()
    await session.refresh(task)
    return SchedulerTaskRead.model_validate(task)


@router.patch("/{task_id}")
async def update_task(
    task_id: int, payload: SchedulerTaskUpdate, admin: AdminUserDep, session: SessionDep
) -> SchedulerTaskRead:
    """Toggle or reschedule a task."""
    task = await session.get(SchedulerTask, task_id)
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )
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
        target_id=task.id,
    )
    await session.commit()
    await session.refresh(task)
    return SchedulerTaskRead.model_validate(task)


@router.post("/{task_id}/run", status_code=status.HTTP_202_ACCEPTED)
async def trigger_task(task_id: int, _admin: AdminUserDep, session: SessionDep) -> dict[str, str]:
    """Mark a task due now; the runner picks it up on its next tick."""
    task = await session.get(SchedulerTask, task_id)
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )
    from mailguardian.utils import utcnow

    task.next_run_at = utcnow()
    session.add(task)
    await session.commit()
    return {"status": "scheduled"}
