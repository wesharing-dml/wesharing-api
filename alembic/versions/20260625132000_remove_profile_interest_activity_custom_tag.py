"""remove profile interest activity custom tag

Revision ID: 20260625132000
Revises: 20260625123000
Create Date: 2026-06-25 13:20:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260625132000"
down_revision: Union[str, Sequence[str], None] = "20260625123000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE profile_tags
            SET is_active = false,
                updated_at = now()
            WHERE category = 'interest_activities'
              AND deleted_at IS NULL
              AND label = '기타조정(직접입력)';
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            WITH existing AS (
                SELECT id
                FROM profile_tags
                WHERE category = 'interest_activities'
                  AND deleted_at IS NULL
                  AND label = '기타조정(직접입력)'
                ORDER BY id
                LIMIT 1
            ),
            reactivated AS (
                UPDATE profile_tags AS pt
                SET sort_order = 9,
                    is_active = true,
                    updated_at = now()
                FROM existing
                WHERE pt.id = existing.id
                RETURNING pt.id
            )
            INSERT INTO profile_tags (category, label, sort_order, is_active, created_at, updated_at)
            SELECT 'interest_activities', '기타조정(직접입력)', 9, true, now(), now()
            WHERE NOT EXISTS (SELECT 1 FROM reactivated);
            """
        )
    )
