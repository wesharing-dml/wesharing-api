"""add space_rule_sets table

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-02-20 12:00:00

규칙 등록 3단계(아웃컴/거버넌스/운영·행정) + Admin Rules 5종 저장.
1 Space : N SpaceRuleSet (is_active로 현재 적용 규칙 구분).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, Sequence[str], None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "space_rule_sets",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("space_id", sa.Integer(), nullable=False),
        sa.Column("outcome_description", sa.Text(), nullable=True),
        sa.Column("governance_method", sa.String(50), nullable=True),
        sa.Column("governance_details", sa.Text(), nullable=True),
        sa.Column("admin_rules", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["space_id"], ["spaces.id"], ondelete="CASCADE"),
    )
    op.create_index("idx_space_rule_sets_space_id", "space_rule_sets", ["space_id"], unique=False)
    op.create_index(
        "idx_space_rule_sets_space_active",
        "space_rule_sets",
        ["space_id", "is_active"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_space_rule_sets_space_active", table_name="space_rule_sets")
    op.drop_index("idx_space_rule_sets_space_id", table_name="space_rule_sets")
    op.drop_table("space_rule_sets")
