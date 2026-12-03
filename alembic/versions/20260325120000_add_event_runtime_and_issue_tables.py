"""add event runtime and issue tables

Revision ID: 20260325120000
Revises: 20260324113000
Create Date: 2026-03-25 12:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260325120000"
down_revision: Union[str, Sequence[str], None] = "20260324113000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "event_runtime_qr_codes",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("issued_by_user_id", sa.Integer(), nullable=False),
        sa.Column("qr_token", sa.String(length=120), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["issued_by_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("qr_token"),
    )
    op.create_index("idx_event_runtime_qr_event", "event_runtime_qr_codes", ["event_id"], unique=False)
    op.create_index("idx_event_runtime_qr_token", "event_runtime_qr_codes", ["qr_token"], unique=False)
    op.create_index("idx_event_runtime_qr_active", "event_runtime_qr_codes", ["is_active"], unique=False)
    op.create_index(op.f("ix_event_runtime_qr_codes_created_at"), "event_runtime_qr_codes", ["created_at"], unique=False)
    op.create_index(op.f("ix_event_runtime_qr_codes_deleted_at"), "event_runtime_qr_codes", ["deleted_at"], unique=False)
    op.create_index(op.f("ix_event_runtime_qr_codes_event_id"), "event_runtime_qr_codes", ["event_id"], unique=False)
    op.create_index(op.f("ix_event_runtime_qr_codes_id"), "event_runtime_qr_codes", ["id"], unique=False)
    op.create_index(op.f("ix_event_runtime_qr_codes_issued_by_user_id"), "event_runtime_qr_codes", ["issued_by_user_id"], unique=False)
    op.create_index(op.f("ix_event_runtime_qr_codes_qr_token"), "event_runtime_qr_codes", ["qr_token"], unique=True)

    op.create_table(
        "event_attendance_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("event_participant_id", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=30), nullable=False, server_default="QR"),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="CHECKED_IN"),
        sa.Column("checked_in_at", sa.DateTime(), nullable=False),
        sa.Column("checked_out_at", sa.DateTime(), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["event_participant_id"], ["event_participants.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_event_attendance_event", "event_attendance_logs", ["event_id"], unique=False)
    op.create_index("idx_event_attendance_user", "event_attendance_logs", ["user_id"], unique=False)
    op.create_index("idx_event_attendance_status", "event_attendance_logs", ["status"], unique=False)
    op.create_index(op.f("ix_event_attendance_logs_created_at"), "event_attendance_logs", ["created_at"], unique=False)
    op.create_index(op.f("ix_event_attendance_logs_deleted_at"), "event_attendance_logs", ["deleted_at"], unique=False)
    op.create_index(op.f("ix_event_attendance_logs_event_id"), "event_attendance_logs", ["event_id"], unique=False)
    op.create_index(op.f("ix_event_attendance_logs_id"), "event_attendance_logs", ["id"], unique=False)
    op.create_index(op.f("ix_event_attendance_logs_user_id"), "event_attendance_logs", ["user_id"], unique=False)

    op.create_table(
        "event_live_issues",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("reporter_user_id", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="NEW"),
        sa.Column("reported_at", sa.DateTime(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reporter_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_event_live_issues_event", "event_live_issues", ["event_id"], unique=False)
    op.create_index("idx_event_live_issues_reporter", "event_live_issues", ["reporter_user_id"], unique=False)
    op.create_index("idx_event_live_issues_status", "event_live_issues", ["status"], unique=False)
    op.create_index(op.f("ix_event_live_issues_created_at"), "event_live_issues", ["created_at"], unique=False)
    op.create_index(op.f("ix_event_live_issues_deleted_at"), "event_live_issues", ["deleted_at"], unique=False)
    op.create_index(op.f("ix_event_live_issues_event_id"), "event_live_issues", ["event_id"], unique=False)
    op.create_index(op.f("ix_event_live_issues_id"), "event_live_issues", ["id"], unique=False)
    op.create_index(op.f("ix_event_live_issues_reporter_user_id"), "event_live_issues", ["reporter_user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_event_live_issues_reporter_user_id"), table_name="event_live_issues")
    op.drop_index(op.f("ix_event_live_issues_id"), table_name="event_live_issues")
    op.drop_index(op.f("ix_event_live_issues_event_id"), table_name="event_live_issues")
    op.drop_index(op.f("ix_event_live_issues_deleted_at"), table_name="event_live_issues")
    op.drop_index(op.f("ix_event_live_issues_created_at"), table_name="event_live_issues")
    op.drop_index("idx_event_live_issues_status", table_name="event_live_issues")
    op.drop_index("idx_event_live_issues_reporter", table_name="event_live_issues")
    op.drop_index("idx_event_live_issues_event", table_name="event_live_issues")
    op.drop_table("event_live_issues")

    op.drop_index(op.f("ix_event_attendance_logs_user_id"), table_name="event_attendance_logs")
    op.drop_index(op.f("ix_event_attendance_logs_id"), table_name="event_attendance_logs")
    op.drop_index(op.f("ix_event_attendance_logs_event_id"), table_name="event_attendance_logs")
    op.drop_index(op.f("ix_event_attendance_logs_deleted_at"), table_name="event_attendance_logs")
    op.drop_index(op.f("ix_event_attendance_logs_created_at"), table_name="event_attendance_logs")
    op.drop_index("idx_event_attendance_status", table_name="event_attendance_logs")
    op.drop_index("idx_event_attendance_user", table_name="event_attendance_logs")
    op.drop_index("idx_event_attendance_event", table_name="event_attendance_logs")
    op.drop_table("event_attendance_logs")

    op.drop_index(op.f("ix_event_runtime_qr_codes_qr_token"), table_name="event_runtime_qr_codes")
    op.drop_index(op.f("ix_event_runtime_qr_codes_issued_by_user_id"), table_name="event_runtime_qr_codes")
    op.drop_index(op.f("ix_event_runtime_qr_codes_id"), table_name="event_runtime_qr_codes")
    op.drop_index(op.f("ix_event_runtime_qr_codes_event_id"), table_name="event_runtime_qr_codes")
    op.drop_index(op.f("ix_event_runtime_qr_codes_deleted_at"), table_name="event_runtime_qr_codes")
    op.drop_index(op.f("ix_event_runtime_qr_codes_created_at"), table_name="event_runtime_qr_codes")
    op.drop_index("idx_event_runtime_qr_active", table_name="event_runtime_qr_codes")
    op.drop_index("idx_event_runtime_qr_token", table_name="event_runtime_qr_codes")
    op.drop_index("idx_event_runtime_qr_event", table_name="event_runtime_qr_codes")
    op.drop_table("event_runtime_qr_codes")
