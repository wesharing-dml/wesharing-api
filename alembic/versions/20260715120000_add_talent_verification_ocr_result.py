"""add talent verification ocr result

Revision ID: 20260715120000
Revises: 20260709143000
Create Date: 2026-07-15 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260715120000"
down_revision = "20260709143000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "talent_verification_requests",
        sa.Column(
            "ocr_review_result",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="공식 재능 검증 OCR 자동심사 결과",
        ),
    )


def downgrade() -> None:
    op.drop_column("talent_verification_requests", "ocr_review_result")
