"""add event_reviews table (이벤트 리뷰)

Revision ID: a3b4c5d6e7f8
Revises: f2a3b4c5d6e7
Create Date: 2026-03-06 10:00:00

- event_reviews: 참여자별 이벤트 리뷰 1인 1회 (event_id, user_id 유니크)
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "a3b4c5d6e7f8"
down_revision: Union[str, Sequence[str], None] = "f2a3b4c5d6e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "event_reviews",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.BigInteger(), sa.ForeignKey("events.id"), nullable=False, comment="이벤트 ID"),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False, comment="리뷰 작성자(참여자) user id"),
        sa.Column("overall_experience_rating", sa.Integer(), nullable=False, comment="전반적 이벤트 경험 별점 1~5"),
        sa.Column("space_suitability", sa.String(30), nullable=False, comment="공간 적합도: good_fit / average / disappointing"),
        sa.Column("atmosphere_keywords", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="공간 분위기 키워드 목록"),
        sa.Column("one_line_comment", sa.String(500), nullable=True, comment="한 줄 코멘트 (선택)"),
        sa.Column("space_rating", sa.Integer(), nullable=True, comment="장소 만족도 1~5"),
        sa.Column("content_rating", sa.Integer(), nullable=True, comment="컨텐츠 만족도 1~5"),
        sa.Column("operation_rating", sa.Integer(), nullable=True, comment="운영 만족도 1~5"),
        sa.Column("food_rating", sa.Integer(), nullable=True, comment="음식 만족도 1~5"),
        sa.Column("additional_comments", sa.Text(), nullable=True, comment="추가 의견"),
        sa.Column("operation_adjustment_feedback", sa.String(30), nullable=True, comment="none / needed / strongly_needed"),
        sa.Column("final_open_comments", sa.Text(), nullable=True, comment="다음 이용자/호스트에게 남기는 팁·소감"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_event_reviews_event_id", "event_reviews", ["event_id"], unique=False)
    op.create_index("idx_event_reviews_user_id", "event_reviews", ["user_id"], unique=False)
    op.create_unique_constraint("uq_event_reviews_event_user", "event_reviews", ["event_id", "user_id"])


def downgrade() -> None:
    op.drop_constraint("uq_event_reviews_event_user", "event_reviews", type_="unique")
    op.drop_index("idx_event_reviews_user_id", table_name="event_reviews")
    op.drop_index("idx_event_reviews_event_id", table_name="event_reviews")
    op.drop_table("event_reviews")
