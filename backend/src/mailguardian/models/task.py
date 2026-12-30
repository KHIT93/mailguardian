"""Scheduler tasks: DB-backed periodic jobs (GLOSSARY: scheduler jobs)."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime, UniqueConstraint
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class SchedulerTask(SQLModel, table=True):
    """A persisted periodic job executed by the in-app runner.

    A task belongs to exactly one runner (#240): ``node_id`` NULL means
    the primary's own control-plane work (outbox, checks, digests);
    a set ``node_id`` means that node's local work (heartbeat, command
    poll, log ingestion), claimed only by the process running as that
    node. The pair (name, node_id) is unique — the same handler may
    run on several nodes, one row each.
    """

    __tablename__ = "scheduler_tasks"
    __table_args__ = (UniqueConstraint("name", "node_id"),)

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    name: str = Field(index=True)
    node_id: int | None = Field(
        default=None,
        foreign_key="nodes.id",
        index=True,
    )
    interval_seconds: int
    payload: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    enabled: bool = Field(default=True)
    next_run_at: datetime = Field(
        default_factory=utcnow,
        index=True,
        sa_type=DateTime(timezone=True),
    )
    last_run_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    last_status: str | None = None  # "ok" | "error"
    last_error: str | None = None
    # Multi-node readiness: locking lands with Phase 4 agents.
    locked_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
