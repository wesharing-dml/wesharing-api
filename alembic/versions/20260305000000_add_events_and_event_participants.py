"""add events and event_participants tables (이벤트 제안)

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-03-05 00:00:00

- events: 공간 1:N, 제안자(proposer) FK, activity_date/title/purpose/categories/risk_assess_result
- event_participants: 이벤트 참여자 Event:User 1:N
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c9d0e1f2a3b4"
down_revision: Union[str, Sequence[str], None] = "b8c9d0e1f2a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("space_id", sa.BigInteger(), sa.ForeignKey("spaces.id"), nullable=False, comment="공간 ID"),
        sa.Column("proposer_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False, comment="이벤트 제안자 user id"),
        sa.Column("activity_date", sa.String(10), nullable=False, comment="활동 일정 YYYY-MM-DD"),
        sa.Column("time_slots", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="시간대 선택 목록"),
        sa.Column("title", sa.String(500), nullable=False, comment="활동 제목"),
        sa.Column("expected_participants", sa.Integer(), nullable=False, comment="예상 참여 인원"),
        sa.Column("purpose", sa.Text(), nullable=True, comment="활동 설명/목적"),
        sa.Column("categories", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="카테고리 목록"),
        sa.Column("risk_assess_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="GET /api/risk/assess 응답 전체"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_events_space_id", "events", ["space_id"], unique=False)
    op.create_index("idx_events_proposer_id", "events", ["proposer_id"], unique=False)
    op.create_index("idx_events_activity_date", "events", ["activity_date"], unique=False)

    op.create_table(
        "event_participants",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.BigInteger(), sa.ForeignKey("events.id"), nullable=False, comment="이벤트 ID"),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False, comment="참여자 user id"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_event_participants_event_id", "event_participants", ["event_id"], unique=False)
    op.create_index("idx_event_participants_user_id", "event_participants", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_event_participants_user_id", table_name="event_participants")
    op.drop_index("idx_event_participants_event_id", table_name="event_participants")
    op.drop_table("event_participants")
    op.drop_index("idx_events_activity_date", table_name="events")
    op.drop_index("idx_events_proposer_id", table_name="events")
    op.drop_index("idx_events_space_id", table_name="events")
    op.drop_table("events")
