"""rename apii_space_id to external_space_id (external API 식별자: space_id)

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-02-27 13:00:00

- spaces.apii_space_id -> external_space_id (외부 API 요청 시 space_id 로 사용)
"""
from typing import Sequence, Union

from alembic import op

revision: str = "b8c9d0e1f2a3"
down_revision: Union[str, Sequence[str], None] = "a7b8c9d0e1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "spaces",
        "apii_space_id",
        new_column_name="external_space_id",
        comment="외부 API 식별자(space_id). 외부 통신 시 이 값 사용.",
    )
    op.drop_index("idx_spaces_apii_space_id", table_name="spaces")
    op.create_index("idx_spaces_external_space_id", "spaces", ["external_space_id"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_spaces_external_space_id", table_name="spaces")
    op.alter_column(
        "spaces",
        "external_space_id",
        new_column_name="apii_space_id",
        comment="API&I(에이피아이앤디) space_id",
    )
    op.create_index("idx_spaces_apii_space_id", "spaces", ["apii_space_id"], unique=False)
