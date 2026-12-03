"""add unique constraint event_participants (event_id, user_id)

Revision ID: e1f2a3b4c5d6
Revises: d0e1f2a3b4c5
Create Date: 2026-03-05 20:00:00

- 한 이벤트에 같은 사용자가 중복 참여 불가
"""
from typing import Sequence, Union

from alembic import op

revision: str = "e1f2a3b4c5d6"
down_revision: Union[str, Sequence[str], None] = "d0e1f2a3b4c5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_event_participants_event_user",
        "event_participants",
        ["event_id", "user_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_event_participants_event_user",
        "event_participants",
        type_="unique",
    )
