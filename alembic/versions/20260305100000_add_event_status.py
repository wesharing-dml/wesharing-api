"""add event status column (risk_completed / need_deliberation)

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-03-05 10:00:00

- events.status: risk_pending(기본) | risk_completed(AUTO_APPROVE) | need_deliberation(NEEDS_DELIBERATION)
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d0e1f2a3b4c5"
down_revision: Union[str, Sequence[str], None] = "c9d0e1f2a3b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "events",
        sa.Column("status", sa.String(50), nullable=False, server_default="risk_pending", comment="risk_pending | risk_completed | need_deliberation"),
    )
    op.create_index("idx_events_status", "events", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_events_status", table_name="events")
    op.drop_column("events", "status")
