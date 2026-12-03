"""add push notification scheduled_at

Revision ID: 20260612150000
Revises: 20260612113000
Create Date: 2026-06-12 15:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = "20260612150000"
down_revision = "20260612113000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("push_notifications", sa.Column("scheduled_at", sa.DateTime(), nullable=True, comment="예약 발송 시각. null이면 즉시 발송 대상"))
    op.create_index("ix_push_notifications_scheduled_at", "push_notifications", ["scheduled_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_push_notifications_scheduled_at", table_name="push_notifications")
    op.drop_column("push_notifications", "scheduled_at")
