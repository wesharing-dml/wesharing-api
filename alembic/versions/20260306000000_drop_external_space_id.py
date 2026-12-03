"""drop external_space_id from spaces

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
Create Date: 2026-03-06 00:00:00

- 외부 요청 시 사용하는 식별자는 space_id 컬럼으로 통일, external_space_id 제거
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f2a3b4c5d6e7"
down_revision: Union[str, Sequence[str], None] = "e1f2a3b4c5d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index("idx_spaces_external_space_id", table_name="spaces")
    op.drop_column("spaces", "external_space_id")


def downgrade() -> None:
    op.add_column("spaces", sa.Column("external_space_id", sa.String(), nullable=True))
    op.create_index("idx_spaces_external_space_id", "spaces", ["external_space_id"], unique=False)
