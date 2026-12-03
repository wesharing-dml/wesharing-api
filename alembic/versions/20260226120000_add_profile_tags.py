"""add profile_tags table (B4 태그 상수). 추후 관리자에서 관리.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-02-26 12:00:00

- profile_tags: category, label, sort_order, is_active.
- 예시 데이터: 관심공간, 관심활동, 역할 참여 의사.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f6a7b8c9d0e1"
down_revision: Union[str, Sequence[str], None] = "e5f6a7b8c9d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "profile_tags",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("category", sa.String(50), nullable=False, comment="interest_spaces | interest_activities | role_participation_intention"),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_profile_tags_category_active", "profile_tags", ["category", "is_active"], unique=False)
    op.create_index("ix_profile_tags_category", "profile_tags", ["category"], unique=False)

    # 예시 데이터 (이미지/와이어프레임 예시 기준)
    op.execute(
        sa.text("""
            INSERT INTO profile_tags (category, label, sort_order, is_active)
            VALUES
            ('interest_spaces', '공유 오피스', 1, true),
            ('interest_spaces', '스튜디오', 2, true),
            ('interest_spaces', '갤러리', 3, true),
            ('interest_spaces', '카페/라운지', 4, true),
            ('interest_spaces', '세미나실', 5, true),
            ('interest_spaces', '공방', 6, true),
            ('interest_activities', '기획', 1, true),
            ('interest_activities', '운영', 2, true),
            ('interest_activities', '디자인', 3, true),
            ('interest_activities', '마케팅', 4, true),
            ('interest_activities', '개발', 5, true),
            ('interest_activities', '커뮤니티', 6, true),
            ('role_participation_intention', '기획자', 1, true),
            ('role_participation_intention', '운영자', 2, true),
            ('role_participation_intention', '참여자', 3, true),
            ('role_participation_intention', '후원자', 4, true),
            ('role_participation_intention', '멘토', 5, true)
        """)
    )


def downgrade() -> None:
    op.drop_index("ix_profile_tags_category", table_name="profile_tags")
    op.drop_index("idx_profile_tags_category_active", table_name="profile_tags")
    op.drop_table("profile_tags")
