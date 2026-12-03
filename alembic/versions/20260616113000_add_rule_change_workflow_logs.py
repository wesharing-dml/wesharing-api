"""add rule change workflow logs

Revision ID: 20260616113000
Revises: 20260615170000
Create Date: 2026-06-16 11:30:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260616113000"
down_revision = "20260615170000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rule_change_signal_logs",
        sa.Column("space_id", sa.Integer(), nullable=True),
        sa.Column("apind_space_id", sa.String(length=255), nullable=True, comment="APIND/DML 외부 공간 식별자"),
        sa.Column("dml_event_id", sa.Integer(), nullable=True),
        sa.Column("event_id", sa.String(length=255), nullable=True, comment="APIND signal payload event_id"),
        sa.Column("approval_type", sa.String(length=50), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("trigger_context", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("apind_status_code", sa.Integer(), nullable=True),
        sa.Column("apind_response", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.String(length=30), server_default="SKIPPED", nullable=False),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["dml_event_id"], ["events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["space_id"], ["spaces.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_rule_change_signal_logs_apind_space", "rule_change_signal_logs", ["apind_space_id"], unique=False)
    op.create_index("idx_rule_change_signal_logs_event", "rule_change_signal_logs", ["dml_event_id"], unique=False)
    op.create_index("idx_rule_change_signal_logs_space", "rule_change_signal_logs", ["space_id"], unique=False)
    op.create_index("idx_rule_change_signal_logs_status", "rule_change_signal_logs", ["status"], unique=False)
    op.create_index("idx_rule_change_signal_logs_submitted_at", "rule_change_signal_logs", ["submitted_at"], unique=False)
    op.create_index(op.f("ix_rule_change_signal_logs_created_at"), "rule_change_signal_logs", ["created_at"], unique=False)
    op.create_index(op.f("ix_rule_change_signal_logs_deleted_at"), "rule_change_signal_logs", ["deleted_at"], unique=False)

    op.create_table(
        "rule_change_workflow_logs",
        sa.Column("space_id", sa.Integer(), nullable=True),
        sa.Column("apind_space_id", sa.String(length=255), nullable=True),
        sa.Column("dml_event_id", sa.Integer(), nullable=True),
        sa.Column("event_id", sa.String(length=255), nullable=True),
        sa.Column("apind_proposal_id", sa.String(length=255), nullable=True),
        sa.Column("dml_proposal_id", sa.String(length=320), nullable=True),
        sa.Column("workflow_step", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("response", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["dml_event_id"], ["events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["space_id"], ["spaces.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_rule_change_workflow_logs_apind_proposal", "rule_change_workflow_logs", ["apind_proposal_id"], unique=False)
    op.create_index("idx_rule_change_workflow_logs_event", "rule_change_workflow_logs", ["dml_event_id"], unique=False)
    op.create_index("idx_rule_change_workflow_logs_occurred_at", "rule_change_workflow_logs", ["occurred_at"], unique=False)
    op.create_index("idx_rule_change_workflow_logs_proposal", "rule_change_workflow_logs", ["dml_proposal_id"], unique=False)
    op.create_index("idx_rule_change_workflow_logs_space", "rule_change_workflow_logs", ["space_id"], unique=False)
    op.create_index("idx_rule_change_workflow_logs_status", "rule_change_workflow_logs", ["status"], unique=False)
    op.create_index("idx_rule_change_workflow_logs_step", "rule_change_workflow_logs", ["workflow_step"], unique=False)
    op.create_index(op.f("ix_rule_change_workflow_logs_created_at"), "rule_change_workflow_logs", ["created_at"], unique=False)
    op.create_index(op.f("ix_rule_change_workflow_logs_deleted_at"), "rule_change_workflow_logs", ["deleted_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_rule_change_workflow_logs_deleted_at"), table_name="rule_change_workflow_logs")
    op.drop_index(op.f("ix_rule_change_workflow_logs_created_at"), table_name="rule_change_workflow_logs")
    op.drop_index("idx_rule_change_workflow_logs_step", table_name="rule_change_workflow_logs")
    op.drop_index("idx_rule_change_workflow_logs_status", table_name="rule_change_workflow_logs")
    op.drop_index("idx_rule_change_workflow_logs_space", table_name="rule_change_workflow_logs")
    op.drop_index("idx_rule_change_workflow_logs_proposal", table_name="rule_change_workflow_logs")
    op.drop_index("idx_rule_change_workflow_logs_occurred_at", table_name="rule_change_workflow_logs")
    op.drop_index("idx_rule_change_workflow_logs_event", table_name="rule_change_workflow_logs")
    op.drop_index("idx_rule_change_workflow_logs_apind_proposal", table_name="rule_change_workflow_logs")
    op.drop_table("rule_change_workflow_logs")

    op.drop_index(op.f("ix_rule_change_signal_logs_deleted_at"), table_name="rule_change_signal_logs")
    op.drop_index(op.f("ix_rule_change_signal_logs_created_at"), table_name="rule_change_signal_logs")
    op.drop_index("idx_rule_change_signal_logs_submitted_at", table_name="rule_change_signal_logs")
    op.drop_index("idx_rule_change_signal_logs_status", table_name="rule_change_signal_logs")
    op.drop_index("idx_rule_change_signal_logs_space", table_name="rule_change_signal_logs")
    op.drop_index("idx_rule_change_signal_logs_event", table_name="rule_change_signal_logs")
    op.drop_index("idx_rule_change_signal_logs_apind_space", table_name="rule_change_signal_logs")
    op.drop_table("rule_change_signal_logs")
