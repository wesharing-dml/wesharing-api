"""add event review summary caches

Revision ID: 20260622152000
Revises: 20260619162000
Create Date: 2026-06-22 15:20:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260622152000"
down_revision: Union[str, None] = "20260619162000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "event_review_summary_caches",
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("space_id", sa.Integer(), nullable=False),
        sa.Column("review_type", sa.String(length=30), nullable=False, comment="SPACE_REVIEW | EVENT_REVIEW"),
        sa.Column("status", sa.String(length=30), server_default="SUCCESS", nullable=False, comment="SUCCESS | ERROR"),
        sa.Column("review_count", sa.Integer(), server_default="0", nullable=False, comment="APIND 요약 반영 리뷰 수"),
        sa.Column("ai_summary", sa.Text(), nullable=True, comment="APIND AI 리뷰 요약"),
        sa.Column("last_review_id", sa.Integer(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(), nullable=True, comment="APIND 리뷰 요약 마지막 동기화 시각"),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="APIND 요청 payload"),
        sa.Column("response", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="APIND 응답 body"),
        sa.Column("error_message", sa.Text(), nullable=True, comment="APIND 동기화 실패 메시지"),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["last_review_id"], ["event_reviews.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["space_id"], ["spaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", "review_type", name="uq_event_review_summary_cache_event_type"),
    )
    op.create_index(op.f("ix_event_review_summary_caches_created_at"), "event_review_summary_caches", ["created_at"], unique=False)
    op.create_index(op.f("ix_event_review_summary_caches_deleted_at"), "event_review_summary_caches", ["deleted_at"], unique=False)
    op.create_index(op.f("ix_event_review_summary_caches_event_id"), "event_review_summary_caches", ["event_id"], unique=False)
    op.create_index(op.f("ix_event_review_summary_caches_space_id"), "event_review_summary_caches", ["space_id"], unique=False)
    op.create_index("idx_event_review_summary_caches_last_review", "event_review_summary_caches", ["last_review_id"], unique=False)
    op.create_index("idx_event_review_summary_caches_space_type", "event_review_summary_caches", ["space_id", "review_type"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_event_review_summary_caches_space_type", table_name="event_review_summary_caches")
    op.drop_index("idx_event_review_summary_caches_last_review", table_name="event_review_summary_caches")
    op.drop_index(op.f("ix_event_review_summary_caches_space_id"), table_name="event_review_summary_caches")
    op.drop_index(op.f("ix_event_review_summary_caches_event_id"), table_name="event_review_summary_caches")
    op.drop_index(op.f("ix_event_review_summary_caches_deleted_at"), table_name="event_review_summary_caches")
    op.drop_index(op.f("ix_event_review_summary_caches_created_at"), table_name="event_review_summary_caches")
    op.drop_table("event_review_summary_caches")
