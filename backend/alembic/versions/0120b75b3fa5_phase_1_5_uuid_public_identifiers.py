"""phase 1.5: uuid public identifiers

Revision ID: 0120b75b3fa5
Revises: fa71e7dfbb71
Create Date: 2026-12-20 22:15:43.004395

Adds uuid columns (public handles) to the tables that lacked one.
Existing rows are backfilled before the columns become NOT NULL, so
this applies cleanly to a running database.
"""

from typing import Sequence, Union
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0120b75b3fa5"
down_revision: Union[str, None] = "fa71e7dfbb71"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("domains", "list_entries", "scheduler_tasks", "webauthn_credentials")


def _backfill_uuids(table: str) -> None:
    """Fill uuid values for pre-existing rows.

    PostgreSQL 13+ does it in one statement; other dialects (the SQLite
    scratch database the autogenerate workflow uses) get a portable
    row-by-row backfill with the same result.
    """
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(f"UPDATE {table} SET uuid = gen_random_uuid() WHERE uuid IS NULL")
        return
    rows = bind.execute(sa.text(f"SELECT id FROM {table} WHERE uuid IS NULL")).fetchall()
    for row_id, in rows:
        bind.execute(
            sa.text(f"UPDATE {table} SET uuid = :uuid WHERE id = :row_id"),
            {"uuid": str(uuid4()), "row_id": row_id},
        )


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("uuid", sa.Uuid(), nullable=True))
        # Backfill rows created before the column existed.
        _backfill_uuids(table)
        op.alter_column(table, "uuid", existing_type=sa.Uuid(), nullable=False)
        op.create_index(op.f(f"ix_{table}_uuid"), table, ["uuid"], unique=True)


def downgrade() -> None:
    for table in TABLES:
        op.drop_index(op.f(f"ix_{table}_uuid"), table_name=table)
        op.drop_column(table, "uuid")
