"""add user_profiles table (1:1 with users)

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-02-24 12:00:00

프로필 구성: 관심공간/관심활동/역할참여의사, 실무기술/전문지식/희망분야, 자격 문서.
User 1:1 UserProfile.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, Sequence[str], None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_profiles",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("interest_spaces", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("interest_activities", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("role_participation_intention", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("practical_skills", sa.Text(), nullable=True),
        sa.Column("expert_knowledge", sa.Text(), nullable=True),
        sa.Column("desired_interest_area", sa.Text(), nullable=True),
        sa.Column("qualification_documents", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("user_id", name="uq_user_profiles_user_id"),
    )
    op.create_index("idx_user_profiles_user_id", "user_profiles", ["user_id"], unique=True)


def downgrade() -> None:
    op.drop_index("idx_user_profiles_user_id", table_name="user_profiles")
    op.drop_table("user_profiles")
