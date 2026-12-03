"""add terms locale

Revision ID: 20260701110000
Revises: 20260625132000
Create Date: 2026-07-01 11:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260701110000"
down_revision: Union[str, None] = "20260625132000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "terms",
        sa.Column("locale", sa.String(length=10), nullable=False, server_default="ko", comment="표시 언어 locale"),
    )
    op.drop_constraint("terms_term_key_key", "terms", type_="unique")
    op.create_unique_constraint("uq_terms_term_key_locale", "terms", ["term_key", "locale"])
    op.create_index(
        "idx_terms_type_category_locale_active",
        "terms",
        ["term_type", "category", "locale", "is_active"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_terms_type_category_locale_active", table_name="terms")
    op.drop_constraint("uq_terms_term_key_locale", "terms", type_="unique")
    op.create_unique_constraint("terms_term_key_key", "terms", ["term_key"])
    op.drop_column("terms", "locale")
