"""remove EVENT_OPEN/EVENT_CLOSED lifecycle statuses

Revision ID: c4b7f6a9d321
Revises: a9c3e6f4b812
Create Date: 2026-04-23 10:15:00
"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "c4b7f6a9d321"
down_revision: Union[str, None] = "a9c3e6f4b812"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE events
        SET lifecycle_status = CASE
            WHEN lifecycle_status = 'EVENT_OPEN' THEN 'EVENT_IN_PROGRESS'
            WHEN lifecycle_status = 'EVENT_CLOSED' THEN 'EVENT_COMPLETED'
            ELSE lifecycle_status
        END
        WHERE lifecycle_status IN ('EVENT_OPEN', 'EVENT_CLOSED')
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE events
        SET lifecycle_status = CASE
            WHEN lifecycle_status = 'EVENT_IN_PROGRESS' THEN 'EVENT_OPEN'
            WHEN lifecycle_status = 'EVENT_COMPLETED' THEN 'EVENT_CLOSED'
            ELSE lifecycle_status
        END
        WHERE lifecycle_status IN ('EVENT_IN_PROGRESS', 'EVENT_COMPLETED')
        """
    )

