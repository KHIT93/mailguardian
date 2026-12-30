"""Node commands: work the primary dispatches to a node (#240).

The database is the bus (the issue's design: metadata forwarding and
command dispatch via the scheduler). The primary's console writes a
pending row; the node's ``node.dispatch`` task claims it on its next
poll, runs the command through the same host-command seam the local
Dashboard uses, and records the outcome. The console polls the row.

Commands are deliberately few and boring — queue management and
forcing the policy re-render — and every dispatch is audited on the
primary at request time, with the actor who asked for it.
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow

STATUS_PENDING = "pending"
STATUS_DONE = "done"
STATUS_ERROR = "error"


class NodeCommand(SQLModel, table=True):
    """One dispatched command and its outcome."""

    __tablename__ = "node_commands"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    node_id: int = Field(foreign_key="nodes.id", index=True)
    command: str = Field(index=True)
    payload: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    status: str = Field(default=STATUS_PENDING, index=True)
    result: str | None = None
    error: str | None = None
    requested_by: int | None = Field(default=None, foreign_key="users.id")
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
    claimed_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    finished_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
