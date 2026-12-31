"""telemetry: device_infos + call_log_entries

Revision ID: d7e9a2c4b810
Revises: c6d44319588a
Create Date: 2026-12-31 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import app.db.types

revision: str = 'd7e9a2c4b810'
down_revision: Union[str, None] = 'c6d44319588a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'device_infos',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('device_id', sa.String(length=128), nullable=False),
        sa.Column('platform', sa.String(length=16), nullable=True),
        sa.Column('manufacturer', sa.String(length=80), nullable=True),
        sa.Column('model', sa.String(length=120), nullable=True),
        sa.Column('os_version', sa.String(length=40), nullable=True),
        sa.Column('app_version', sa.String(length=40), nullable=True),
        sa.Column('first_seen_at', app.db.types.UTCDateTime(timezone=True),
                  server_default=sa.text('CURRENT_TIMESTAMP(6)'), nullable=False),
        sa.Column('last_seen_at', app.db.types.UTCDateTime(timezone=True),
                  server_default=sa.text('CURRENT_TIMESTAMP(6)'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'device_id', name='uq_device_infos_user_device'),
    )
    op.create_index('ix_device_infos_user_id', 'device_infos', ['user_id'])

    op.create_table(
        'call_log_entries',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('device_id', sa.String(length=128), nullable=True),
        sa.Column('number_enc', sa.LargeBinary(length=255), nullable=True),
        sa.Column('number_hmac', sa.String(length=64), nullable=True),
        sa.Column('number_last4', sa.String(length=8), nullable=True),
        sa.Column('contact_name', sa.String(length=200), nullable=True),
        sa.Column('direction', sa.String(length=16), nullable=False),
        sa.Column('called_at', app.db.types.UTCDateTime(timezone=True), nullable=False),
        sa.Column('duration_s', sa.Integer(), nullable=False),
        sa.Column('created_at', app.db.types.UTCDateTime(timezone=True),
                  server_default=sa.text('CURRENT_TIMESTAMP(6)'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'number_hmac', 'called_at', 'direction', name='uq_call_log_dedup'),
    )
    op.create_index('ix_call_log_entries_user_id', 'call_log_entries', ['user_id'])
    op.create_index('ix_call_log_entries_number_hmac', 'call_log_entries', ['number_hmac'])


def downgrade() -> None:
    op.drop_index('ix_call_log_entries_number_hmac', table_name='call_log_entries')
    op.drop_index('ix_call_log_entries_user_id', table_name='call_log_entries')
    op.drop_table('call_log_entries')
    op.drop_index('ix_device_infos_user_id', table_name='device_infos')
    op.drop_table('device_infos')
