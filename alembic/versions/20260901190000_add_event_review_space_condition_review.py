"""store proposer review image condition review

Revision ID: 20260901190000
Revises: 20260821190000
Create Date: 2026-09-01 19:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260901190000"
down_revision = "20260821190000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "event_reviews",
        sa.Column(
            "space_condition_review",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="이벤트 제안자 리뷰 첨부 사진에 대한 APIND 공간 상태 AI 검토 결과",
        ),
    )


def downgrade() -> None:
    op.drop_column("event_reviews", "space_condition_review")
