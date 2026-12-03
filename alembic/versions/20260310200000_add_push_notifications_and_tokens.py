"""add push notifications and user push tokens

Revision ID: 20260310200000
Revises: 20260310173000
Create Date: 2026-03-10 20:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260310200000"
down_revision: Union[str, Sequence[str], None] = "20260310173000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_push_tokens",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("fcm_token", sa.String(), nullable=False, comment="FCM registration token"),
        sa.Column("platform", sa.String(length=20), nullable=False, comment="IOS / ANDROID / WEB"),
        sa.Column("device_id", sa.String(length=100), nullable=True, comment="앱 내부 디바이스 식별자"),
        sa.Column("app_version", sa.String(length=50), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("device_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_user_push_tokens_user_active", "user_push_tokens", ["user_id", "is_active"], unique=False)
    op.create_index("idx_user_push_tokens_device_id", "user_push_tokens", ["device_id"], unique=False)
    op.create_index(op.f("ix_user_push_tokens_deleted_at"), "user_push_tokens", ["deleted_at"], unique=False)
    op.create_index(op.f("ix_user_push_tokens_fcm_token"), "user_push_tokens", ["fcm_token"], unique=True)
    op.create_index(op.f("ix_user_push_tokens_user_id"), "user_push_tokens", ["user_id"], unique=False)

    op.create_table(
        "push_notifications",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("notification_type", sa.String(length=50), nullable=False, comment="알림 종류"),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("target_endpoint", sa.String(length=255), nullable=True, comment="FE가 다시 호출할 API endpoint"),
        sa.Column("target_method", sa.String(length=10), server_default="GET", nullable=False),
        sa.Column("target_params", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("delivery_status", sa.String(length=20), server_default="QUEUED", nullable=False),
        sa.Column("send_attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("is_read", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("read_at", sa.DateTime(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_push_notifications_user_created", "push_notifications", ["user_id", "created_at"], unique=False)
    op.create_index("idx_push_notifications_user_read", "push_notifications", ["user_id", "is_read"], unique=False)
    op.create_index("idx_push_notifications_delivery_status", "push_notifications", ["delivery_status"], unique=False)
    op.create_index(op.f("ix_push_notifications_deleted_at"), "push_notifications", ["deleted_at"], unique=False)
    op.create_index(op.f("ix_push_notifications_user_id"), "push_notifications", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_push_notifications_user_id"), table_name="push_notifications")
    op.drop_index(op.f("ix_push_notifications_deleted_at"), table_name="push_notifications")
    op.drop_index("idx_push_notifications_delivery_status", table_name="push_notifications")
    op.drop_index("idx_push_notifications_user_read", table_name="push_notifications")
    op.drop_index("idx_push_notifications_user_created", table_name="push_notifications")
    op.drop_table("push_notifications")

    op.drop_index(op.f("ix_user_push_tokens_user_id"), table_name="user_push_tokens")
    op.drop_index(op.f("ix_user_push_tokens_fcm_token"), table_name="user_push_tokens")
    op.drop_index(op.f("ix_user_push_tokens_deleted_at"), table_name="user_push_tokens")
    op.drop_index("idx_user_push_tokens_device_id", table_name="user_push_tokens")
    op.drop_index("idx_user_push_tokens_user_active", table_name="user_push_tokens")
    op.drop_table("user_push_tokens")
