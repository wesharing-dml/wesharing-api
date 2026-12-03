"""update profile interest activity tags

Revision ID: 20260625123000
Revises: 20260623143000
Create Date: 2026-06-25 12:30:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260625123000"
down_revision: Union[str, Sequence[str], None] = "20260623143000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NEW_LABELS = [
    "공연",
    "워크샵",
    "파티",
    "토론",
    "마켓",
    "회의",
    "축제",
    "독서모임",
    "기타조정(직접입력)",
]

OLD_LABELS = [
    "기획",
    "운영",
    "디자인",
    "마케팅",
    "개발",
    "커뮤니티",
]


def _sql_values(labels: list[str]) -> str:
    values = []
    for index, label in enumerate(labels, start=1):
        escaped_label = label.replace("'", "''")
        values.append(f"({index}, '{escaped_label}')")
    return ", ".join(values)


def _sync_interest_activity_labels(labels: list[str]) -> None:
    op.execute(
        sa.text(
            f"""
            SELECT setval(
                pg_get_serial_sequence('profile_tags', 'id'),
                COALESCE((SELECT MAX(id) FROM profile_tags), 1),
                true
            );

            WITH desired(sort_order, label) AS (
                VALUES {_sql_values(labels)}
            ),
            existing AS (
                SELECT
                    id,
                    row_number() OVER (ORDER BY sort_order, id) AS rn
                FROM profile_tags
                WHERE category = 'interest_activities'
                  AND deleted_at IS NULL
            ),
            updated AS (
                UPDATE profile_tags AS pt
                SET label = desired.label,
                    sort_order = desired.sort_order,
                    is_active = true,
                    updated_at = now()
                FROM desired
                JOIN existing ON existing.rn = desired.sort_order
                WHERE pt.id = existing.id
                RETURNING desired.sort_order
            )
            INSERT INTO profile_tags (category, label, sort_order, is_active, created_at, updated_at)
            SELECT 'interest_activities', desired.label, desired.sort_order, true, now(), now()
            FROM desired
            LEFT JOIN updated ON updated.sort_order = desired.sort_order
            WHERE updated.sort_order IS NULL;

            UPDATE profile_tags
            SET is_active = false,
                updated_at = now()
            WHERE category = 'interest_activities'
              AND deleted_at IS NULL
              AND sort_order > {len(labels)};
            """
        )
    )


def upgrade() -> None:
    _sync_interest_activity_labels(NEW_LABELS)


def downgrade() -> None:
    _sync_interest_activity_labels(OLD_LABELS)
