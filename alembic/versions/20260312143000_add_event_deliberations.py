"""add event deliberations

Revision ID: 20260312143000
Revises: 20260312103000
Create Date: 2026-03-12 14:30:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260312143000"
down_revision: Union[str, Sequence[str], None] = "20260312103000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "event_deliberations",
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("space_id", sa.Integer(), nullable=False),
        sa.Column("proposer_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=50), server_default="REQUESTED", nullable=False, comment="REQUESTED | IN_REVIEW | COMPLETED | CANCELLED"),
        sa.Column("risk_score", sa.Float(), nullable=True, comment="이벤트 제안 당시 리스크 스코어"),
        sa.Column("risk_class", sa.String(length=20), nullable=True, comment="Low | Medium | High"),
        sa.Column("proposal_content", sa.Text(), nullable=False, comment="이벤트 제안자가 작성한 숙의 제안 내용"),
        sa.Column("requester_notes", sa.Text(), nullable=True, comment="추가 메모"),
        sa.Column("summary_title", sa.String(length=255), nullable=True, comment="숙의 제안서 제목"),
        sa.Column("summary_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="API&D 요약 응답"),
        sa.Column("approval_context", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="조건부 승인/숙의 맥락"),
        sa.Column("conflict_points", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="충돌/추가 확인 포인트"),
        sa.Column("event_summary_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="이벤트 요약 스냅샷"),
        sa.Column("space_rule_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="공간 규칙 요약"),
        sa.Column("peer_group_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="피어 그룹 스냅샷"),
        sa.Column("peer_response_target_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("peer_response_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["space_id"], ["spaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["proposer_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", name="uq_event_deliberations_event"),
    )
    op.create_index("idx_event_deliberations_space_status", "event_deliberations", ["space_id", "status"], unique=False)
    op.create_index("idx_event_deliberations_proposer_status", "event_deliberations", ["proposer_id", "status"], unique=False)
    op.create_index(op.f("ix_event_deliberations_deleted_at"), "event_deliberations", ["deleted_at"], unique=False)
    op.create_index(op.f("ix_event_deliberations_event_id"), "event_deliberations", ["event_id"], unique=False)
    op.create_index(op.f("ix_event_deliberations_space_id"), "event_deliberations", ["space_id"], unique=False)
    op.create_index(op.f("ix_event_deliberations_proposer_id"), "event_deliberations", ["proposer_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_event_deliberations_proposer_id"), table_name="event_deliberations")
    op.drop_index(op.f("ix_event_deliberations_space_id"), table_name="event_deliberations")
    op.drop_index(op.f("ix_event_deliberations_event_id"), table_name="event_deliberations")
    op.drop_index(op.f("ix_event_deliberations_deleted_at"), table_name="event_deliberations")
    op.drop_index("idx_event_deliberations_proposer_status", table_name="event_deliberations")
    op.drop_index("idx_event_deliberations_space_status", table_name="event_deliberations")
    op.drop_table("event_deliberations")
