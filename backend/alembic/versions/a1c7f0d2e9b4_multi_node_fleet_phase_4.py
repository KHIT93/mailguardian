"""multi-node: node state, node-scoped tasks, dispatched commands (#240)

Revision ID: a1c7f0d2e9b4
Revises: 9dc4806699b2
Create Date: 2026-12-30 09:00:00.000000

Nodes carry their own heartbeat snapshot (services, queue, disk, load)
beside a last_seen_at stamp; scheduler tasks gain a node_id so each
process runs exactly its own work (the primary's control-plane jobs
stay NULL-scoped); and node_commands is the dispatch queue the primary
writes and each node's poll claims.
"""

from typing import Sequence, Union

import sqlalchemy as sa
import sqlmodel
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'a1c7f0d2e9b4'
down_revision: Union[str, None] = '9dc4806699b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Nodes: the heartbeat's landing place. The JSON default is the
    # plain '{}' literal — PostgreSQL coerces it to the column's json
    # type and SQLite stores (and SQLAlchemy re-reads) it as text.
    op.add_column(
        'nodes',
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        'nodes',
        sa.Column(
            'last_report',
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.add_column(
        'nodes',
        sa.Column(
            'offline',
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )

    # Scheduler tasks: scope to one node. The old unique index on name
    # alone is replaced by the (name, node_id) pair — the same handler
    # may exist on several nodes, one row each. Batch mode: SQLite has
    # no ALTER for constraints, so the table is rebuilt there and
    # altered in place on PostgreSQL.
    with op.batch_alter_table("scheduler_tasks") as batch_op:
        batch_op.drop_index(op.f("ix_scheduler_tasks_name"))
        batch_op.create_index(
            op.f("ix_scheduler_tasks_name"), ["name"], unique=False
        )
        batch_op.add_column(sa.Column("node_id", sa.Integer(), nullable=True))
        batch_op.create_index(
            op.f("ix_scheduler_tasks_node_id"), ["node_id"], unique=False
        )
        batch_op.create_foreign_key(
            "fk_scheduler_tasks_node_id_nodes",
            "nodes",
            ["node_id"],
            ["id"],
        )
        batch_op.create_unique_constraint(
            "uq_scheduler_tasks_name_node_id",
            ["name", "node_id"],
        )

    # The dispatch queue: one row per command per node.
    op.create_table('node_commands',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('uuid', sa.Uuid(), nullable=False),
    sa.Column('node_id', sa.Integer(), nullable=False),
    sa.Column('command', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('status', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
    sa.Column('result', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    sa.Column('error', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    sa.Column('requested_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['node_id'], ['nodes.id'], ),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_node_commands_claimed_at'), 'node_commands', ['claimed_at'], unique=False)
    op.create_index(op.f('ix_node_commands_command'), 'node_commands', ['command'], unique=False)
    op.create_index(op.f('ix_node_commands_created_at'), 'node_commands', ['created_at'], unique=False)
    op.create_index(op.f('ix_node_commands_finished_at'), 'node_commands', ['finished_at'], unique=False)
    op.create_index(op.f('ix_node_commands_node_id'), 'node_commands', ['node_id'], unique=False)
    op.create_index(op.f('ix_node_commands_requested_by'), 'node_commands', ['requested_by'], unique=False)
    op.create_index(op.f('ix_node_commands_status'), 'node_commands', ['status'], unique=False)
    op.create_index(op.f('ix_node_commands_uuid'), 'node_commands', ['uuid'], unique=True)


def downgrade() -> None:
    op.drop_index(op.f('ix_node_commands_uuid'), table_name='node_commands')
    op.drop_index(op.f('ix_node_commands_status'), table_name='node_commands')
    op.drop_index(op.f('ix_node_commands_requested_by'), table_name='node_commands')
    op.drop_index(op.f('ix_node_commands_node_id'), table_name='node_commands')
    op.drop_index(op.f('ix_node_commands_finished_at'), table_name='node_commands')
    op.drop_index(op.f('ix_node_commands_created_at'), table_name='node_commands')
    op.drop_index(op.f('ix_node_commands_command'), table_name='node_commands')
    op.drop_index(op.f('ix_node_commands_claimed_at'), table_name='node_commands')
    op.drop_table('node_commands')
    with op.batch_alter_table("scheduler_tasks") as batch_op:
        batch_op.drop_constraint(
            "uq_scheduler_tasks_name_node_id", type_="unique"
        )
        batch_op.drop_constraint(
            "fk_scheduler_tasks_node_id_nodes", type_="foreignkey"
        )
        batch_op.drop_index(op.f("ix_scheduler_tasks_node_id"))
        batch_op.drop_column("node_id")
        batch_op.drop_index(op.f("ix_scheduler_tasks_name"))
        batch_op.create_index(
            op.f("ix_scheduler_tasks_name"), ["name"], unique=True
        )
    op.drop_column('nodes', 'offline')
    op.drop_column('nodes', 'last_report')
    op.drop_column('nodes', 'last_seen_at')
