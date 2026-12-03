"""unify space and rule status fields

Revision ID: 20260309123000
Revises: 20260309120000
Create Date: 2026-03-09 12:30:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260309123000"
down_revision: Union[str, Sequence[str], None] = "20260309120000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("space_rule_sets", sa.Column("status", sa.String(length=20), nullable=True))
    op.alter_column("space_rule_sets", "rule_registration_stage", new_column_name="registration_stage")
    op.alter_column("space_rule_sets", "is_active", server_default=sa.text("false"))

    op.execute(
        """
        UPDATE space_rule_sets
        SET status = CASE
            WHEN is_active = true THEN 'completed'
            ELSE 'draft'
        END
        """
    )
    op.alter_column("space_rule_sets", "status", nullable=False, server_default=sa.text("'draft'"))

    op.execute(
        """
        UPDATE spaces
        SET status = CASE
            WHEN status = 'active' THEN 'completed'
            ELSE 'draft'
        END
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE spaces
        SET status = CASE
            WHEN status = 'completed' THEN 'active'
            ELSE 'draft'
        END
        """
    )

    op.alter_column("space_rule_sets", "is_active", server_default=sa.text("true"))
    op.alter_column("space_rule_sets", "registration_stage", new_column_name="rule_registration_stage")
    op.drop_column("space_rule_sets", "status")
