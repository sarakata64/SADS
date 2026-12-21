"""notification cursors (webhooks)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-21 12:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import sads.db.types

revision: str = '0007'
down_revision: str | None = '0006'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'notification_cursors',
        sa.Column('name', sa.String(length=64), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('updated_at', sads.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.Column('last_ok_at', sads.db.types.UTCDateTime(timezone=True), nullable=True),
        sa.Column('last_error', sa.String(length=500), nullable=True),
        sa.Column('last_error_at', sads.db.types.UTCDateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('name'),
    )


def downgrade() -> None:
    op.drop_table('notification_cursors')
