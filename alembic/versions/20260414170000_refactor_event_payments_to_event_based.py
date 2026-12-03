"""refactor event payments to event based

Revision ID: 20260414170000
Revises: 20260413123000
Create Date: 2026-04-14 17:00:00
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260414170000"
down_revision = "20260413123000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("uq_event_payments_event_participant", "event_payments", type_="unique")
    op.alter_column("event_payments", "event_participant_id", existing_type=sa.Integer(), nullable=True)
    op.create_unique_constraint("uq_event_payments_event_user", "event_payments", ["event_id", "user_id"])


def downgrade() -> None:
    op.drop_constraint("uq_event_payments_event_user", "event_payments", type_="unique")
    op.alter_column("event_payments", "event_participant_id", existing_type=sa.Integer(), nullable=False)
    op.create_unique_constraint("uq_event_payments_event_participant", "event_payments", ["event_participant_id"])
