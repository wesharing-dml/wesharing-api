"""add category to push notifications

Revision ID: 20260324113000
Revises: 20260317150000
Create Date: 2026-03-24 11:30:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260324113000"
down_revision: Union[str, Sequence[str], None] = "20260317150000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "push_notifications",
        sa.Column(
            "category",
            sa.String(length=50),
            nullable=False,
            server_default="normal",
            comment="알림 카테고리",
        ),
    )
    op.create_index("ix_push_notifications_category", "push_notifications", ["category"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_push_notifications_category", table_name="push_notifications")
    op.drop_column("push_notifications", "category")
