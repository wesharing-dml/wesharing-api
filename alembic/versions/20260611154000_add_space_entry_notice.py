"""add space entry notice

Revision ID: 20260611154000
Revises: 20260604143000
Create Date: 2026-06-11 15:40:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "20260611154000"
down_revision: Union[str, None] = "20260604143000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("spaces", sa.Column("entry_notice", sa.Text(), nullable=True, comment="별도 출입 공지 내용"))


def downgrade() -> None:
    op.drop_column("spaces", "entry_notice")
