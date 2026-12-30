"""household (SPIDY Personal): companies.kind, employees.relationship + sponsor_id

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("companies", sa.Column("kind", sa.String(length=16), nullable=False, server_default="business"))
    with op.batch_alter_table("employees") as batch:
        batch.add_column(sa.Column("relationship", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("sponsor_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key("fk_employees_sponsor", "employees", ["sponsor_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    with op.batch_alter_table("employees") as batch:
        batch.drop_constraint("fk_employees_sponsor", type_="foreignkey")
        batch.drop_column("sponsor_id")
        batch.drop_column("relationship")
    op.drop_column("companies", "kind")
