"""add apind rule change proposals

Revision ID: 20260615143000
Revises: 20260612162000
Create Date: 2026-06-15 14:30:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260615143000"
down_revision = "20260612162000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "apind_rule_change_proposals",
        sa.Column("space_id", sa.Integer(), nullable=False),
        sa.Column("apind_space_id", sa.String(length=255), nullable=False, comment="APIND/DML 외부 공간 식별자(spaces.space_id)"),
        sa.Column("apind_proposal_id", sa.String(length=255), nullable=False, comment="APIND 룰 변경 제안 원본 ID"),
        sa.Column("dml_proposal_id", sa.String(length=320), nullable=False, comment="DML FE API에서 쓰는 apind-* proposal_id"),
        sa.Column("proposal_status", sa.String(length=50), server_default="PROPOSED", nullable=False),
        sa.Column("decision_status", sa.String(length=30), server_default="pending", nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("proposed_changes", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("evidence_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("raw_response", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("callback_status", sa.String(length=30), nullable=True, comment="PENDING | SYNCED | FAILED | SKIPPED"),
        sa.Column("callback_retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("callback_last_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("callback_last_success_at", sa.DateTime(), nullable=True),
        sa.Column("callback_last_error", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("decided_by_user_id", sa.Integer(), nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["space_id"], ["spaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("apind_proposal_id", name="uq_apind_rule_change_proposals_apind_id"),
        sa.UniqueConstraint("dml_proposal_id", name="uq_apind_rule_change_proposals_dml_id"),
    )
    op.create_index("idx_apind_rule_change_proposals_apind_space", "apind_rule_change_proposals", ["apind_space_id"], unique=False)
    op.create_index("idx_apind_rule_change_proposals_space", "apind_rule_change_proposals", ["space_id"], unique=False)
    op.create_index("idx_apind_rule_change_proposals_status", "apind_rule_change_proposals", ["decision_status"], unique=False)
    op.create_index(op.f("ix_apind_rule_change_proposals_created_at"), "apind_rule_change_proposals", ["created_at"], unique=False)
    op.create_index(op.f("ix_apind_rule_change_proposals_deleted_at"), "apind_rule_change_proposals", ["deleted_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_apind_rule_change_proposals_deleted_at"), table_name="apind_rule_change_proposals")
    op.drop_index(op.f("ix_apind_rule_change_proposals_created_at"), table_name="apind_rule_change_proposals")
    op.drop_index("idx_apind_rule_change_proposals_status", table_name="apind_rule_change_proposals")
    op.drop_index("idx_apind_rule_change_proposals_space", table_name="apind_rule_change_proposals")
    op.drop_index("idx_apind_rule_change_proposals_apind_space", table_name="apind_rule_change_proposals")
    op.drop_table("apind_rule_change_proposals")
