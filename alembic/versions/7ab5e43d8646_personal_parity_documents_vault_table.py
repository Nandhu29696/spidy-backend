"""personal parity: documents vault table

Revision ID: 7ab5e43d8646
Revises: 44149437b6c4
Create Date: 2026-12-29 13:38:09.763295
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import app.db.types

revision: str = '7ab5e43d8646'
down_revision: Union[str, None] = '44149437b6c4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'documents',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('tenant_id', sa.Uuid(), nullable=False),
        sa.Column('member_id', sa.Uuid(), nullable=False),
        sa.Column('doc_type', sa.String(length=32), nullable=False),
        sa.Column('number_enc', sa.LargeBinary(), nullable=True),
        sa.Column('number_hmac', sa.LargeBinary(length=32), nullable=True),
        sa.Column('number_last4', sa.String(length=4), nullable=True),
        sa.Column('issue_date', sa.Date(), nullable=True),
        sa.Column('expiry_date', sa.Date(), nullable=False),
        sa.Column('source', sa.String(length=16), nullable=False),
        sa.Column('created_at', app.db.types.UTCDateTime(), server_default=sa.text('CURRENT_TIMESTAMP(6)'), nullable=False),
        sa.Column('updated_at', app.db.types.UTCDateTime(), nullable=True),
        sa.Column('deleted_at', app.db.types.UTCDateTime(), nullable=True),
        sa.ForeignKeyConstraint(['member_id'], ['family_members.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['tenant_id'], ['family_groups.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_documents_member_id'), 'documents', ['member_id'], unique=False)
    op.create_index(op.f('ix_documents_number_hmac'), 'documents', ['number_hmac'], unique=False)
    op.create_index(op.f('ix_documents_tenant_id'), 'documents', ['tenant_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_documents_tenant_id'), table_name='documents')
    op.drop_index(op.f('ix_documents_number_hmac'), table_name='documents')
    op.drop_index(op.f('ix_documents_member_id'), table_name='documents')
    op.drop_table('documents')
