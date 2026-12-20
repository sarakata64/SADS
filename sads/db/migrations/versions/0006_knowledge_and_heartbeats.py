"""knowledge base (with FTS5 index) and scheduler heartbeats

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-20 18:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import sads.db.types

revision: str = '0006'
down_revision: str | None = '0005'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'knowledge_docs',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('scope', sa.String(length=64), nullable=False),
        sa.Column('project_id', sa.String(length=32), nullable=True),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('source', sa.String(length=16), nullable=False),
        sa.Column('path', sa.String(length=500), nullable=False),
        sa.Column('title', sa.String(length=300), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('sha', sa.String(length=64), nullable=False),
        sa.Column('task_id', sa.String(length=32), nullable=True),
        sa.Column('promoted_from', sa.String(length=32), nullable=True),
        sa.Column('edited_by', sa.String(length=100), nullable=True),
        sa.Column('created_at', sads.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sads.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name='fk_knowledge_docs_project_id'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('knowledge_docs', schema=None) as batch_op:
        batch_op.create_index('ix_knowledge_docs_scope', ['scope'], unique=False)
        batch_op.create_index('ix_knowledge_docs_project_id', ['project_id'], unique=False)
        batch_op.create_index(
            'ix_knowledge_scope_source_path', ['scope', 'source', 'path'], unique=False
        )
    # Full-text index. ``doc_id`` and ``scope`` are stored, not tokenised: every query
    # filters on scope, so one project's knowledge can never match another's search.
    op.execute(
        "CREATE VIRTUAL TABLE knowledge_fts USING fts5("
        "doc_id UNINDEXED, scope UNINDEXED, title, body, "
        "tokenize = 'unicode61 remove_diacritics 2')"
    )
    op.create_table(
        'scheduler_heartbeats',
        sa.Column('worker_id', sa.String(length=200), nullable=False),
        sa.Column('host', sa.String(length=100), nullable=False),
        sa.Column('pid', sa.Integer(), nullable=False),
        sa.Column('started_at', sads.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.Column('seen_at', sads.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.Column('active', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('worker_id'),
    )


def downgrade() -> None:
    op.drop_table('scheduler_heartbeats')
    op.execute("DROP TABLE IF EXISTS knowledge_fts")
    with op.batch_alter_table('knowledge_docs', schema=None) as batch_op:
        batch_op.drop_index('ix_knowledge_scope_source_path')
        batch_op.drop_index('ix_knowledge_docs_project_id')
        batch_op.drop_index('ix_knowledge_docs_scope')
    op.drop_table('knowledge_docs')
