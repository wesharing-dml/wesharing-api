"""expand badge system

Revision ID: 20260317150000
Revises: 20260317120000
Create Date: 2026-03-17 15:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260317150000"
down_revision: Union[str, Sequence[str], None] = "20260317120000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("badges", sa.Column("code", sa.String(length=100), nullable=True, comment="배지 코드"))
    op.add_column("badges", sa.Column("category", sa.String(length=100), nullable=True, comment="배지 분류"))
    op.add_column("badges", sa.Column("description", sa.Text(), nullable=True, comment="배지 설명"))
    op.add_column("badges", sa.Column("maintain_condition", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="유지 조건(JSON)"))
    op.add_column("badges", sa.Column("system_benefits", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="시스템 혜택(JSON)"))
    op.add_column("badges", sa.Column("governance_benefits", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="거버넌스 혜택(JSON)"))
    op.add_column("badges", sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"))

    op.execute("UPDATE badges SET code = CONCAT('BADGE_', id::text) WHERE code IS NULL")
    op.execute("UPDATE badges SET badge_name = 'Unnamed Badge' WHERE badge_name IS NULL")
    op.alter_column("badges", "code", nullable=False)
    op.alter_column("badges", "badge_name", nullable=False)
    op.create_index("ix_badges_code", "badges", ["code"], unique=True)
    op.create_index("ix_badges_category", "badges", ["category"], unique=False)
    op.create_index("ix_badges_is_active", "badges", ["is_active"], unique=False)

    op.alter_column("badges", "image", type_=sa.String(length=500), existing_nullable=True)

    op.add_column("user_badges", sa.Column("status", sa.String(length=30), nullable=False, server_default="EARNED", comment="EARNED | REVOKED"))
    op.add_column("user_badges", sa.Column("source", sa.String(length=50), nullable=True, comment="AUTO | MANUAL"))
    op.add_column("user_badges", sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="획득 근거(Receipts & Logs)"))
    op.add_column("user_badges", sa.Column("is_visible_on_profile", sa.Boolean(), nullable=False, server_default="true", comment="프로필 표시 여부"))
    op.add_column("user_badges", sa.Column("earned_at", sa.DateTime(), nullable=True, comment="획득 시각"))
    op.add_column("user_badges", sa.Column("revoked_at", sa.DateTime(), nullable=True, comment="회수 시각"))
    op.create_index("ix_user_badges_status", "user_badges", ["status"], unique=False)

    op.execute("UPDATE user_badges SET earned_at = created_at WHERE earned_at IS NULL")


def downgrade() -> None:
    op.drop_index("ix_user_badges_status", table_name="user_badges")
    op.drop_column("user_badges", "revoked_at")
    op.drop_column("user_badges", "earned_at")
    op.drop_column("user_badges", "is_visible_on_profile")
    op.drop_column("user_badges", "evidence")
    op.drop_column("user_badges", "source")
    op.drop_column("user_badges", "status")

    op.alter_column("badges", "image", type_=sa.String(), existing_nullable=True)
    op.drop_index("ix_badges_is_active", table_name="badges")
    op.drop_index("ix_badges_category", table_name="badges")
    op.drop_index("ix_badges_code", table_name="badges")
    op.drop_column("badges", "is_active")
    op.drop_column("badges", "governance_benefits")
    op.drop_column("badges", "system_benefits")
    op.drop_column("badges", "maintain_condition")
    op.drop_column("badges", "description")
    op.drop_column("badges", "category")
    op.drop_column("badges", "code")
