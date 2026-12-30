"""personal parity: reminders.task_id links a reminder to its Plan task

Revision ID: 0090ed5338b7
Revises: 7ab5e43d8646
Create Date: 2026-12-29
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0090ed5338b7'
down_revision: Union[str, None] = '7ab5e43d8646'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FK = "fk_reminders_task_id_tasks"


def upgrade() -> None:
    op.add_column('reminders', sa.Column('task_id', sa.Uuid(), nullable=True))
    op.create_foreign_key(_FK, 'reminders', 'tasks', ['task_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    op.drop_constraint(_FK, 'reminders', type_='foreignkey')
    op.drop_column('reminders', 'task_id')
