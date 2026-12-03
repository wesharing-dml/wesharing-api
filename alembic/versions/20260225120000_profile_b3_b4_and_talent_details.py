"""profile: B3+B4만, status(draft/complete) / user_talents: talent_details JSONB

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-02-25 12:00:00

- user_profiles: B3(닉네임/위치/자기소개/프로필사진), B4(관심 태그), status(draft|complete).
  기존 B5 컬럼 제거(재능 테이블로 이관).
- user_talents: talent_details JSONB (재능 관련 5개 필드 배열 저장).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, Sequence[str], None] = "d4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # user_profiles: B3+B4+status
    op.add_column("user_profiles", sa.Column("nickname", sa.String(), nullable=True))
    op.add_column("user_profiles", sa.Column("location", sa.String(length=200), nullable=True))
    op.add_column("user_profiles", sa.Column("brief_introduction", sa.Text(), nullable=True))
    op.add_column("user_profiles", sa.Column("profile_image", sa.String(length=500), nullable=True))
    op.add_column(
        "user_profiles",
        sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
    )
    op.drop_column("user_profiles", "practical_skills")
    op.drop_column("user_profiles", "expert_knowledge")
    op.drop_column("user_profiles", "desired_interest_area")
    op.drop_column("user_profiles", "qualification_documents")

    # user_talents: 재능 관련 5개 필드 배열 → JSONB
    op.add_column(
        "user_talents",
        sa.Column(
            "talent_details",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="재능 관련 5개 필드 배열(실무기술/전문지식/희망분야/자격 등) JSON",
        ),
    )


def downgrade() -> None:
    op.drop_column("user_talents", "talent_details")

    op.add_column("user_profiles", sa.Column("qualification_documents", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("user_profiles", sa.Column("desired_interest_area", sa.Text(), nullable=True))
    op.add_column("user_profiles", sa.Column("expert_knowledge", sa.Text(), nullable=True))
    op.add_column("user_profiles", sa.Column("practical_skills", sa.Text(), nullable=True))
    op.drop_column("user_profiles", "status")
    op.drop_column("user_profiles", "profile_image")
    op.drop_column("user_profiles", "brief_introduction")
    op.drop_column("user_profiles", "location")
    op.drop_column("user_profiles", "nickname")
