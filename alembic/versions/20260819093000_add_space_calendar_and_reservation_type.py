"""add space calendar occupancy and space-only reservations

Revision ID: 20260819093000
Revises: 20260818173000
Create Date: 2026-08-19 09:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260819093000"
down_revision: Union[str, Sequence[str], None] = "20260818173000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "events",
        sa.Column("reservation_type", sa.String(length=20), nullable=False, server_default="MEETING", comment="MEETING | SPACE_ONLY"),
    )
    op.create_index("ix_events_reservation_type", "events", ["reservation_type"], unique=False)
    op.add_column(
        "spaces",
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default="Asia/Seoul", comment="IANA timezone"),
    )
    op.add_column(
        "spaces",
        sa.Column("weekly_operating_schedule", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_table(
        "space_calendar_entries",
        sa.Column("space_id", sa.Integer(), sa.ForeignKey("spaces.id"), nullable=False),
        sa.Column("event_id", sa.Integer(), sa.ForeignKey("events.id", ondelete="CASCADE"), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("entry_type", sa.String(length=20), nullable=False),
        sa.Column("start_at", sa.DateTime(), nullable=False),
        sa.Column("end_at", sa.DateTime(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("reference_code", sa.String(length=100), nullable=True),
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_space_calendar_entries_space_id", "space_calendar_entries", ["space_id"], unique=False)
    op.create_index("ix_space_calendar_entries_event_id", "space_calendar_entries", ["event_id"], unique=False)
    op.create_index(
        "ix_space_calendar_entries_space_active_window",
        "space_calendar_entries",
        ["space_id", "is_active", "start_at", "end_at"],
        unique=False,
    )
    # Existing confirmed/in-progress events predate the calendar table. Preserve their
    # occupancy during rollout; new cross-midnight reservations are split by the service.
    op.execute(
        """
        INSERT INTO space_calendar_entries
            (space_id, event_id, created_by_user_id, entry_type, start_at, end_at, is_active, reference_code, created_at, updated_at)
        SELECT e.space_id, e.id, e.proposer_id, 'BOOKING', e.activity_start_at, e.activity_end_at, true,
               CONCAT('EVENT-', e.id), NOW(), NOW()
        FROM events e
        WHERE e.deleted_at IS NULL
          AND e.lifecycle_status IN ('PAYMENT_COMPLETED', 'EVENT_IN_PROGRESS')
          AND e.activity_start_at IS NOT NULL
          AND e.activity_end_at IS NOT NULL
          AND e.activity_end_at > e.activity_start_at
        """
    )


def downgrade() -> None:
    op.drop_index("ix_space_calendar_entries_space_active_window", table_name="space_calendar_entries")
    op.drop_index("ix_space_calendar_entries_event_id", table_name="space_calendar_entries")
    op.drop_index("ix_space_calendar_entries_space_id", table_name="space_calendar_entries")
    op.drop_table("space_calendar_entries")
    op.drop_column("spaces", "weekly_operating_schedule")
    op.drop_column("spaces", "timezone")
    op.drop_index("ix_events_reservation_type", table_name="events")
    op.drop_column("events", "reservation_type")
