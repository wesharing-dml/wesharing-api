"""add event lifecycle status

Revision ID: 20260325152000
Revises: 20260325133000
Create Date: 2026-03-25 15:20:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260325152000"
down_revision: Union[str, Sequence[str], None] = "20260325133000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "events",
        sa.Column(
            "lifecycle_status",
            sa.String(length=50),
            nullable=False,
            server_default="PROPOSED",
            comment=(
                "PROPOSED | UNDER_REVIEW | LIGHT_DELIBERATION_REQUIRED | GENERAL_DELIBERATION_REQUIRED | "
                "DELIBERATION_IN_PROGRESS | APPROVED | PAYMENT_PENDING | PAYMENT_IN_PROGRESS | PAYMENT_COMPLETED | "
                "EVENT_IN_PROGRESS | EVENT_COMPLETED | CANCELLED | FAILED"
            ),
        ),
    )
    op.create_index("idx_events_lifecycle_status", "events", ["lifecycle_status"], unique=False)

    op.execute(
        """
        UPDATE events
        SET lifecycle_status = CASE
            WHEN status = 'risk_pending' THEN 'UNDER_REVIEW'
            WHEN status = 'risk_completed' THEN 'PAYMENT_PENDING'
            WHEN status = 'light_deliberation_required' THEN 'LIGHT_DELIBERATION_REQUIRED'
            WHEN status = 'need_deliberation' THEN 'GENERAL_DELIBERATION_REQUIRED'
            WHEN status = 'deliberation_requested' THEN 'DELIBERATION_IN_PROGRESS'
            ELSE 'PROPOSED'
        END
        WHERE deleted_at IS NULL
        """
    )

    op.execute(
        """
        UPDATE events e
        SET lifecycle_status = 'PAYMENT_COMPLETED'
        WHERE EXISTS (
            SELECT 1
            FROM event_payments p
            WHERE p.event_id = e.id
              AND p.deleted_at IS NULL
              AND p.status = 'COMPLETED'
        )
        """
    )

    op.execute(
        """
        UPDATE events e
        SET lifecycle_status = 'CANCELLED'
        WHERE EXISTS (
            SELECT 1
            FROM event_payments p
            WHERE p.event_id = e.id
              AND p.deleted_at IS NULL
              AND p.status = 'CANCELLED'
        )
        """
    )

    op.execute(
        """
        UPDATE events e
        SET lifecycle_status = 'FAILED'
        WHERE EXISTS (
            SELECT 1
            FROM event_payments p
            WHERE p.event_id = e.id
              AND p.deleted_at IS NULL
              AND p.status = 'FAILED'
        )
        """
    )

    op.execute(
        """
        UPDATE events e
        SET lifecycle_status = 'EVENT_IN_PROGRESS'
        WHERE EXISTS (
            SELECT 1
            FROM event_attendance_logs l
            WHERE l.event_id = e.id
              AND l.deleted_at IS NULL
              AND l.status = 'CHECKED_IN'
        )
        """
    )

    op.alter_column("events", "lifecycle_status", server_default=None)


def downgrade() -> None:
    op.drop_index("idx_events_lifecycle_status", table_name="events")
    op.drop_column("events", "lifecycle_status")

