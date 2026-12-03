"""add space_rule_set_histories table

Revision ID: 20260310173000
Revises: 20260310163000
Create Date: 2026-03-10 17:30:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260310173000"
down_revision: Union[str, Sequence[str], None] = "20260310163000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "space_rule_set_histories",
        sa.Column("space_rule_set_id", sa.BigInteger(), nullable=False, comment="공간 규칙 ID"),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="변경 전 값(변경된 필드만)"),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="변경 후 값(변경된 필드만)"),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["space_rule_set_id"], ["space_rule_sets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_space_rule_set_histories_rule_set_id",
        "space_rule_set_histories",
        ["space_rule_set_id"],
        unique=False,
    )
    op.create_index(
        "idx_space_rule_set_histories_created_at",
        "space_rule_set_histories",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_space_rule_set_histories_deleted_at"),
        "space_rule_set_histories",
        ["deleted_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_space_rule_set_histories_deleted_at"), table_name="space_rule_set_histories")
    op.drop_index("idx_space_rule_set_histories_created_at", table_name="space_rule_set_histories")
    op.drop_index("idx_space_rule_set_histories_rule_set_id", table_name="space_rule_set_histories")
    op.drop_table("space_rule_set_histories")
