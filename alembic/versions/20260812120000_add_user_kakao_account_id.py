"""add Kakao OAuth account identity to users

Revision ID: 20260812120000
Revises: 20260803213000
Create Date: 2026-08-12 12:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260812120000"
down_revision: Union[str, Sequence[str], None] = "20260803213000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "kakao_account_id",
            sa.String(length=100),
            nullable=True,
            comment="카카오 로그인 사용자 고유 ID. 카카오 access token은 저장하지 않습니다.",
        ),
    )
    op.create_index("ix_users_kakao_account_id", "users", ["kakao_account_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_users_kakao_account_id", table_name="users")
    op.drop_column("users", "kakao_account_id")
