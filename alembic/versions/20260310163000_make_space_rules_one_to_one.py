"""make space_rule_sets one-to-one with spaces

Revision ID: 20260310163000
Revises: 20260309123000
Create Date: 2026-03-10 16:30:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260310163000"
down_revision: Union[str, Sequence[str], None] = "20260309123000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM space_rule_sets
        WHERE id IN (
            SELECT id
            FROM (
                SELECT
                    id,
                    ROW_NUMBER() OVER (
                        PARTITION BY space_id
                        ORDER BY
                            CASE WHEN deleted_at IS NULL THEN 0 ELSE 1 END,
                            updated_at DESC,
                            id DESC
                    ) AS rn
                FROM space_rule_sets
            ) ranked
            WHERE ranked.rn > 1
        )
        """
    )
    op.create_index(
        "uq_space_rule_sets_space_id",
        "space_rule_sets",
        ["space_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_space_rule_sets_space_id", table_name="space_rule_sets")
