"""add user signup vc type

Revision ID: 20260615161000
Revises: 20260615143000
Create Date: 2026-06-15 16:10:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "20260615161000"
down_revision = "20260615143000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("did_signup_vc_type", sa.String(length=50), nullable=True, comment="가입증명 발급 응답의 검증용 vcType"),
    )


def downgrade() -> None:
    op.drop_column("users", "did_signup_vc_type")
