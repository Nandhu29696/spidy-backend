"""voice clone: voice_samples table

Revision ID: c6d44319588a
Revises: 3e856da2e204
Create Date: 2026-12-30 15:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import app.db.types

revision: str = 'c6d44319588a'
down_revision: Union[str, None] = '3e856da2e204'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'voice_samples',
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('format', sa.String(length=8), nullable=False),
        sa.Column('duration_ms', sa.Integer(), nullable=False),
        sa.Column('byte_size', sa.Integer(), nullable=False),
        sa.Column('sample_rate', sa.Integer(), nullable=True),
        sa.Column('storage_path', sa.String(length=300), nullable=False),
        sa.Column('dek_wrapped', sa.LargeBinary(length=255), nullable=False),
        sa.Column('dek_key_version', sa.String(length=32), nullable=False),
        sa.Column('created_at', app.db.types.UTCDateTime(timezone=True),
                  server_default=sa.text('CURRENT_TIMESTAMP(6)'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id'),
    )


def downgrade() -> None:
    op.drop_table('voice_samples')
