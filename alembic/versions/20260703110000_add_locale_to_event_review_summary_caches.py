"""add locale to event review summary caches

Revision ID: 20260703110000
Revises: 20260702163000
Create Date: 2026-07-03 11:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260703110000"
down_revision: Union[str, Sequence[str], None] = "20260702163000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "event_review_summary_caches",
        sa.Column("locale", sa.String(length=10), server_default="ko", nullable=False, comment="AI 요약 언어 locale"),
    )
    op.drop_constraint("uq_event_review_summary_cache_event_type", "event_review_summary_caches", type_="unique")
    op.create_unique_constraint(
        "uq_event_review_summary_cache_event_type_locale",
        "event_review_summary_caches",
        ["event_id", "review_type", "locale"],
    )
    op.create_index(
        "idx_event_review_summary_caches_space_type_locale",
        "event_review_summary_caches",
        ["space_id", "review_type", "locale"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_event_review_summary_caches_space_type_locale", table_name="event_review_summary_caches")
    op.drop_constraint("uq_event_review_summary_cache_event_type_locale", "event_review_summary_caches", type_="unique")
    op.create_unique_constraint(
        "uq_event_review_summary_cache_event_type",
        "event_review_summary_caches",
        ["event_id", "review_type"],
    )
    op.drop_column("event_review_summary_caches", "locale")
