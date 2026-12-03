"""add event policy fields

Revision ID: 20260312103000
Revises: 20260311120000
Create Date: 2026-03-12 10:30:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260312103000"
down_revision: Union[str, Sequence[str], None] = "20260311120000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("events", sa.Column("activity_end_date", sa.String(length=10), nullable=True, comment="활동 종료일 YYYY-MM-DD"))
    op.add_column("events", sa.Column("start_time", sa.String(length=5), nullable=True, comment="시작 시각 HH:MM"))
    op.add_column("events", sa.Column("end_time", sa.String(length=5), nullable=True, comment="종료 시각 HH:MM"))
    op.add_column("events", sa.Column("participation_mode", sa.String(length=50), nullable=True, comment="커뮤니티 내부 | 초대 기반 | 공개모집 | 외부 방문자 있음"))
    op.add_column("events", sa.Column("equipment_types", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="사용 장비 유형 목록"))
    op.add_column("events", sa.Column("noise_level", sa.String(length=50), nullable=True, comment="조용함 | 일반 대화 | 음악 | 라이브 공연"))
    op.add_column("events", sa.Column("food_policy", sa.String(length=50), nullable=True, comment="없음 | 간단한 다과 | 음식 조리"))
    op.add_column("events", sa.Column("alcohol_policy", sa.String(length=50), nullable=True, comment="없음 | 제한적 음주 | 있음"))
    op.add_column("events", sa.Column("special_requests", sa.Text(), nullable=True, comment="행사 목적 및 특별 요청"))


def downgrade() -> None:
    op.drop_column("events", "special_requests")
    op.drop_column("events", "alcohol_policy")
    op.drop_column("events", "food_policy")
    op.drop_column("events", "noise_level")
    op.drop_column("events", "equipment_types")
    op.drop_column("events", "participation_mode")
    op.drop_column("events", "end_time")
    op.drop_column("events", "start_time")
    op.drop_column("events", "activity_end_date")
