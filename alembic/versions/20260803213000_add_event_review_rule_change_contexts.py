"""add APIND rule-change contexts to event reviews

Revision ID: 20260803213000
Revises: 20260715120000
Create Date: 2026-08-03 21:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260803213000"
down_revision: Union[str, Sequence[str], None] = "20260715120000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "event_reviews",
        sa.Column(
            "apind_rule_change_contexts",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="APIND 리뷰 분석 규칙 변경 맥락 목록(context_tag, direction, evidence, confidence, analysis_version)",
        ),
    )
    op.add_column(
        "event_reviews",
        sa.Column("apind_rule_change_analysis_status", sa.String(length=30), nullable=True, comment="PENDING | SUCCESS | ERROR"),
    )
    op.add_column(
        "event_reviews",
        sa.Column("apind_rule_change_analyzed_at", sa.DateTime(), nullable=True, comment="APIND 규칙 변경 맥락 분석 시각"),
    )


def downgrade() -> None:
    op.drop_column("event_reviews", "apind_rule_change_analyzed_at")
    op.drop_column("event_reviews", "apind_rule_change_analysis_status")
    op.drop_column("event_reviews", "apind_rule_change_contexts")
