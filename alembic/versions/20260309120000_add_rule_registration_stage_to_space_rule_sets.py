"""add rule_registration_stage to space_rule_sets

Revision ID: 20260309120000
Revises: a3b4c5d6e7f8
Create Date: 2026-03-09 12:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260309120000"
down_revision: Union[str, Sequence[str], None] = "a3b4c5d6e7f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "space_rule_sets",
        sa.Column("rule_registration_stage", sa.String(length=50), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("space_rule_sets", "rule_registration_stage")
