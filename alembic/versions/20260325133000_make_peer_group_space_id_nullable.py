"""make peer_groups.space_id nullable

Revision ID: 20260325133000
Revises: 20260325120000
Create Date: 2026-03-25 13:30:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260325133000"
down_revision: Union[str, Sequence[str], None] = "20260325120000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("peer_groups", "space_id", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    op.alter_column("peer_groups", "space_id", existing_type=sa.Integer(), nullable=False)

