"""add Naver and Google OAuth account identities to users

Revision ID: 20260812143000
Revises: 20260812120000
Create Date: 2026-08-12 14:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260812143000"
down_revision: Union[str, Sequence[str], None] = "20260812120000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "naver_account_id",
            sa.String(length=255),
            nullable=True,
            comment="네이버 로그인 사용자 고유 ID. 네이버 access token은 저장하지 않습니다.",
        ),
    )
    op.create_index("ix_users_naver_account_id", "users", ["naver_account_id"], unique=True)
    op.add_column(
        "users",
        sa.Column(
            "google_account_id",
            sa.String(length=255),
            nullable=True,
            comment="Google 로그인 사용자 고유 ID(sub). Google access token은 저장하지 않습니다.",
        ),
    )
    op.create_index("ix_users_google_account_id", "users", ["google_account_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_users_google_account_id", table_name="users")
    op.drop_column("users", "google_account_id")
    op.drop_index("ix_users_naver_account_id", table_name="users")
    op.drop_column("users", "naver_account_id")
