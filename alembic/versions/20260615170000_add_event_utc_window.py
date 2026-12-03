"""add event utc window

Revision ID: 20260615170000
Revises: 20260615161000
Create Date: 2026-06-15 17:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "20260615170000"
down_revision = "20260615161000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("events", sa.Column("activity_start_at", sa.DateTime(), nullable=True, comment="이벤트 시작 시각 UTC"))
    op.add_column("events", sa.Column("activity_end_at", sa.DateTime(), nullable=True, comment="이벤트 종료 시각 UTC"))
    op.create_index("idx_events_activity_start_at", "events", ["activity_start_at"], unique=False)
    op.create_index("idx_events_activity_end_at", "events", ["activity_end_at"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_events_activity_end_at", table_name="events")
    op.drop_index("idx_events_activity_start_at", table_name="events")
    op.drop_column("events", "activity_end_at")
    op.drop_column("events", "activity_start_at")
