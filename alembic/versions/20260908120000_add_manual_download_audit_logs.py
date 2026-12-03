"""add manual download audit logs

Revision ID: 20260908120000
Revises: 20260901190000
Create Date: 2026-09-08 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = "20260908120000"
down_revision = "20260901190000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "manual_download_audit_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("manual_id", sa.BigInteger(), nullable=False),
        sa.Column("outcome", sa.String(length=30), nullable=False),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_manual_download_audit_logs_manual_created", "manual_download_audit_logs", ["manual_id", "created_at"])
    op.create_index("idx_manual_download_audit_logs_user_created", "manual_download_audit_logs", ["user_id", "created_at"])
    op.create_index("ix_manual_download_audit_logs_user_id", "manual_download_audit_logs", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_manual_download_audit_logs_user_id", table_name="manual_download_audit_logs")
    op.drop_index("idx_manual_download_audit_logs_user_created", table_name="manual_download_audit_logs")
    op.drop_index("idx_manual_download_audit_logs_manual_created", table_name="manual_download_audit_logs")
    op.drop_table("manual_download_audit_logs")
