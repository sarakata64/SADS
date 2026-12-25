"""notification retries (webhooks)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-25 10:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import sads.db.types

revision: str = '0008'
down_revision: str | None = '0007'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'notification_retries',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('webhook', sa.String(length=64), nullable=False),
        sa.Column('notice', sa.JSON(), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('first_failed_at', sads.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.Column('next_at', sads.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.Column('last_error', sa.String(length=500), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('notification_retries', schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f('ix_notification_retries_webhook'), ['webhook'], unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_notification_retries_next_at'), ['next_at'], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table('notification_retries', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_notification_retries_next_at'))
        batch_op.drop_index(batch_op.f('ix_notification_retries_webhook'))
    op.drop_table('notification_retries')
