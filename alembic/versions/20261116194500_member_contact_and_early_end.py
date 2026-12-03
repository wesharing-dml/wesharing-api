"""Add member contact, reservation contact, and early completion fields."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261116194500"
down_revision = "20261112120000"


def upgrade():
    op.add_column("users", sa.Column("phone_number", sa.String(20)), if_not_exists=True)
    op.add_column("users", sa.Column("contact_email", sa.String(254)), if_not_exists=True)
    op.add_column("events", sa.Column("reservation_contact_snapshot", JSONB()), if_not_exists=True)
    op.add_column("events", sa.Column("early_ended_at", sa.DateTime()), if_not_exists=True)


def downgrade():
    op.drop_column("events", "early_ended_at")
    op.drop_column("events", "reservation_contact_snapshot")
    op.drop_column("users", "contact_email")
    op.drop_column("users", "phone_number")
