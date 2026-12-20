"""phase 1.5: uuid public identifiers

Revision ID: 0120b75b3fa5
Revises: fa71e7dfbb71
Create Date: 2026-12-20 22:15:43.004395

Adds uuid columns (public handles) to the tables that lacked one.
Existing rows are backfilled before the columns become NOT NULL, so
this applies cleanly to a running database.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0120b75b3fa5"
down_revision: Union[str, None] = "fa71e7dfbb71"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("domains", "list_entries", "scheduler_tasks", "webauthn_credentials")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("uuid", sa.Uuid(), nullable=True))
        # Backfill rows created before the column existed (PostgreSQL 13+).
        op.execute(f"UPDATE {table} SET uuid = gen_random_uuid() WHERE uuid IS NULL")
        op.alter_column(table, "uuid", existing_type=sa.Uuid(), nullable=False)
        op.create_index(op.f(f"ix_{table}_uuid"), table, ["uuid"], unique=True)


def downgrade() -> None:
    for table in TABLES:
        op.drop_index(op.f(f"ix_{table}_uuid"), table_name=table)
        op.drop_column(table, "uuid")
