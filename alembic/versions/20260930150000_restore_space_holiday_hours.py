"""Restore holiday hours omitted by the weekday schedule projection.

Revision ID: 20260930150000
Revises: 20260916120000
"""

from alembic import op

revision = "20260930150000"
down_revision = "20260916120000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        WITH holiday_rules AS (
            SELECT DISTINCT ON (space_id)
                space_id,
                COALESCE(admin_rules->'operation_hours'->>'공휴일',
                         admin_rules->'operation_hours'->>'holidays') AS holiday_hours
            FROM space_rule_sets
            WHERE is_active = true AND deleted_at IS NULL
            ORDER BY space_id, id DESC
        )
        UPDATE spaces AS space
        SET opening_hours = COALESCE(space.opening_hours, '{}'::jsonb)
                            || jsonb_build_object('holidays', rules.holiday_hours)
        FROM holiday_rules AS rules
        WHERE space.id = rules.space_id
          AND rules.holiday_hours IS NOT NULL
          AND space.opening_hours->>'holidays' IS NULL
        """
    )


def downgrade() -> None:
    # The restored setting belongs to the owner; removing it would lose user input.
    pass
