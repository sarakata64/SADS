"""mission queue and roadmaps

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-25 12:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import sads.db.types

revision: str = '0009'
down_revision: str | None = '0008'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'roadmaps',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('project_id', sa.String(length=32), nullable=False),
        sa.Column('spec_path', sa.String(length=500), nullable=False),
        sa.Column('instructions', sa.Text(), nullable=False),
        sa.Column(
            'status',
            sa.Enum(
                'planning', 'proposed', 'approved', 'rejected', 'failed',
                name='roadmapstatus', native_enum=False, length=32,
            ),
            nullable=False,
        ),
        sa.Column('proposal', sa.JSON(), nullable=True),
        sa.Column('error', sa.Text(), nullable=False),
        sa.Column('run_id', sa.String(length=32), nullable=True),
        sa.Column('decided_by', sa.String(length=100), nullable=True),
        sa.Column('decided_at', sads.db.types.UTCDateTime(timezone=True), nullable=True),
        sa.Column('created_at', sads.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sads.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('roadmaps', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_roadmaps_project_id'), ['project_id'], unique=False)

    op.create_table(
        'mission_queue',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('project_id', sa.String(length=32), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('goal', sa.Text(), nullable=False),
        sa.Column(
            'status',
            sa.Enum('waiting', 'started', name='queueitemstatus', native_enum=False, length=32),
            nullable=False,
        ),
        sa.Column('roadmap_id', sa.String(length=32), nullable=True),
        sa.Column('mission_id', sa.String(length=32), nullable=True),
        sa.Column('added_by', sa.String(length=100), nullable=False),
        sa.Column('started_at', sads.db.types.UTCDateTime(timezone=True), nullable=True),
        sa.Column('created_at', sads.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sads.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['mission_id'], ['missions.id'], ),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
        sa.ForeignKeyConstraint(['roadmap_id'], ['roadmaps.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('mission_queue', schema=None) as batch_op:
        batch_op.create_index(
            'ix_mission_queue_project_status', ['project_id', 'status'], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table('mission_queue', schema=None) as batch_op:
        batch_op.drop_index('ix_mission_queue_project_status')
    op.drop_table('mission_queue')
    with op.batch_alter_table('roadmaps', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_roadmaps_project_id'))
    op.drop_table('roadmaps')
