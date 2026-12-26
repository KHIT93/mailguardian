"""Versioned instance configuration (#241).

The instance configuration is a singleton row whose ``version`` tracks
the shape of the ``values`` document. The setup wizard writes the
first-run safe defaults into it; ``mgctl upgrade`` (after Alembic has
migrated the schema) walks older versions forward through the upgrade
steps in ``services/instance_config.py``.
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime
from sqlmodel import Field, SQLModel

from mailguardian.utils import utcnow


class InstanceConfig(SQLModel, table=True):
    """The instance's versioned configuration document (one row, id 1)."""

    __tablename__ = "instance_config"

    id: int | None = Field(default=None, primary_key=True)
    uuid: UUID = Field(default_factory=uuid4, index=True, unique=True)
    # The schema version of ``values``; see CURRENT_CONFIG_VERSION.
    version: int = Field(default=1)
    values: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    # Set once the setup wizard's safe-defaults step finishes.
    setup_completed_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"onupdate": utcnow},
    )
