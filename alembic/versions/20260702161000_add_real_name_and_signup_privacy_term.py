"""add real name to users

Revision ID: 20260702161000
Revises: 20260701110000
Create Date: 2026-07-02 16:10:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260702161000"
down_revision: Union[str, Sequence[str], None] = "20260701110000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("real_name", sa.String(length=100), nullable=True, comment="회원가입 시 수집한 실명"),
    )


def downgrade() -> None:
    op.drop_column("users", "real_name")
