"""add event proposal check result columns

Revision ID: 20260313110000
Revises: 20260312143000
Create Date: 2026-03-13 11:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260313110000"
down_revision: Union[str, Sequence[str], None] = "20260312143000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("events", sa.Column("proposal_check_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="정책 규칙 일치/불일치 체크 결과"))
    op.add_column("events", sa.Column("proposal_check_status", sa.String(length=50), nullable=True, comment="AUTO_PASS | LIGHT_DELIBERATION | GENERAL_DELIBERATION"))
    op.add_column("events", sa.Column("mismatch_count", sa.Integer(), server_default="0", nullable=False, comment="정책 체크 불일치 항목 수"))


def downgrade() -> None:
    op.drop_column("events", "mismatch_count")
    op.drop_column("events", "proposal_check_status")
    op.drop_column("events", "proposal_check_result")
