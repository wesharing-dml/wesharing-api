"""add event review images

Revision ID: 20260619114500
Revises: 20260619103000
Create Date: 2026-06-19 11:45:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260619114500"
down_revision: Union[str, None] = "20260619103000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "event_reviews",
        sa.Column("review_images", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="리뷰 첨부 이미지 목록"),
    )


def downgrade() -> None:
    op.drop_column("event_reviews", "review_images")
