"""normalize space fee_policy values

Revision ID: a9c3e6f4b812
Revises: 4e2a7b1c9d10
Create Date: 2026-04-22 17:30:00
"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "a9c3e6f4b812"
down_revision: Union[str, None] = "4e2a7b1c9d10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE spaces
        SET fee_policy = CASE
            WHEN fee_policy IS NULL THEN NULL
            WHEN lower(trim(fee_policy)) IN ('free', '무료', '무상') THEN '무료'
            WHEN lower(trim(fee_policy)) IN ('paid', '유료', 'charge', 'charged') THEN '유료'
            WHEN lower(trim(fee_policy)) IN ('donation', 'donate', '기부') THEN '기부'
            ELSE trim(fee_policy)
        END
        WHERE deleted_at IS NULL
        """
    )


def downgrade() -> None:
    # 정규화 이전 원본 문자열 복원은 불가능하므로 no-op 처리.
    pass

