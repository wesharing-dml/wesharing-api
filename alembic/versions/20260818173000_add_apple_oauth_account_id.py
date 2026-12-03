"""add Apple OAuth account identity to users

Revision ID: 20260818173000
Revises: 20260812143000
Create Date: 2026-08-18 17:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260818173000"
down_revision: Union[str, Sequence[str], None] = "20260812143000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "apple_account_id",
            sa.String(length=255),
            nullable=True,
            comment="Apple 로그인 사용자 고유 ID(sub). Apple identity token은 저장하지 않습니다.",
        ),
    )
    op.create_index("ix_users_apple_account_id", "users", ["apple_account_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_users_apple_account_id", table_name="users")
    op.drop_column("users", "apple_account_id")
