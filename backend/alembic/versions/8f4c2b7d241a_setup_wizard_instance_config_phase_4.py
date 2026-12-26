"""setup wizard: versioned instance configuration (phase 4, #241)

Revision ID: 8f4c2b7d241a
Revises: cc7b82d467ae
Create Date: 2026-12-26 10:00:00.000000

Adds the singleton ``instance_config`` row that carries the versioned
configuration document. ``mgctl upgrade`` (and the setup wizard's
completion step) creates or migrates the row at the current schema
version, so no dialect-specific seed data is needed here.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = '8f4c2b7d241a'
down_revision: Union[str, None] = 'cc7b82d467ae'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'instance_config',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('uuid', sa.Uuid(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('values', sa.JSON(), nullable=False),
        sa.Column('setup_completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_instance_config_uuid'), 'instance_config', ['uuid'], unique=True
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_instance_config_uuid'), table_name='instance_config')
    op.drop_table('instance_config')
