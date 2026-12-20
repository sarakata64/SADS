"""mission-level gate evidence

Gates re-run on a mission's integration commit before delivery are recorded against
the mission, not a task.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-20 14:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0005'
down_revision: str | None = '0004'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('gate_results', schema=None) as batch_op:
        batch_op.alter_column('task_id', existing_type=sa.String(length=32), nullable=True)
        batch_op.add_column(sa.Column('mission_id', sa.String(length=32), nullable=True))
        batch_op.create_index(
            'ix_gate_results_mission_gate_commit', ['mission_id', 'gate', 'commit_sha'], unique=False
        )
        batch_op.create_foreign_key(
            'fk_gate_results_mission_id', 'missions', ['mission_id'], ['id']
        )


def downgrade() -> None:
    with op.batch_alter_table('gate_results', schema=None) as batch_op:
        batch_op.drop_constraint('fk_gate_results_mission_id', type_='foreignkey')
        batch_op.drop_index('ix_gate_results_mission_gate_commit')
        batch_op.drop_column('mission_id')
        batch_op.alter_column('task_id', existing_type=sa.String(length=32), nullable=False)
