"""add space step form fields

Revision ID: a1b2c3d4e5f6
Revises: 01496b40635b
Create Date: 2026-02-19 12:00:00

스텝형 공간 등록 폼용 필드 추가 (Step 1~3)
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, Sequence[str], None] = "01496b40635b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Step 1: 공간 유형 설명, 우편번호, 상세 주소
    op.add_column("spaces", sa.Column("space_type_description", sa.String(), nullable=True))
    op.add_column("spaces", sa.Column("zip_code", sa.String(), nullable=True))
    op.add_column("spaces", sa.Column("address_detail", sa.String(), nullable=True))
    # Step 2: 운영 기간, 입장 방법, 운영 승인 방법
    op.add_column("spaces", sa.Column("operation_period_type", sa.String(), nullable=True))
    op.add_column("spaces", sa.Column("operation_start_date", sa.Date(), nullable=True))
    op.add_column("spaces", sa.Column("operation_end_date", sa.Date(), nullable=True))
    op.add_column("spaces", sa.Column("entry_method", sa.String(), nullable=True))
    op.add_column("spaces", sa.Column("entry_notice_start_date", sa.Date(), nullable=True))
    op.add_column("spaces", sa.Column("entry_notice_end_date", sa.Date(), nullable=True))
    op.add_column("spaces", sa.Column("approval_method", sa.String(), nullable=True))
    op.add_column("spaces", sa.Column("approval_conditions_keywords", sa.Text(), nullable=True))
    # Step 3: 기본 편의시설 수량, 안전/노후/환기 점수
    op.add_column("spaces", sa.Column("basic_amenities_quantity", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("spaces", sa.Column("safety_equipment_score", sa.Integer(), nullable=True))
    op.add_column("spaces", sa.Column("building_condition_score", sa.Integer(), nullable=True))
    op.add_column("spaces", sa.Column("fire_ventilation_score", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("spaces", "fire_ventilation_score")
    op.drop_column("spaces", "building_condition_score")
    op.drop_column("spaces", "safety_equipment_score")
    op.drop_column("spaces", "basic_amenities_quantity")
    op.drop_column("spaces", "approval_conditions_keywords")
    op.drop_column("spaces", "approval_method")
    op.drop_column("spaces", "entry_notice_end_date")
    op.drop_column("spaces", "entry_notice_start_date")
    op.drop_column("spaces", "entry_method")
    op.drop_column("spaces", "operation_end_date")
    op.drop_column("spaces", "operation_start_date")
    op.drop_column("spaces", "operation_period_type")
    op.drop_column("spaces", "address_detail")
    op.drop_column("spaces", "zip_code")
    op.drop_column("spaces", "space_type_description")
