"""add event participant application fields

Revision ID: 20260604143000
Revises: 20260529103000
Create Date: 2026-06-04 14:30:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "20260604143000"
down_revision: Union[str, None] = "20260529103000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "event_participants",
        sa.Column("participant_count", sa.Integer(), nullable=False, server_default="1", comment="신청 참여 인원"),
    )
    op.add_column(
        "event_participants",
        sa.Column("participant_message", sa.Text(), nullable=True, comment="주최자에게 전달하는 참여 메시지"),
    )
    op.add_column(
        "event_participants",
        sa.Column("agreed_rule_term_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="동의한 이벤트/공간 수칙 term id 목록"),
    )
    op.add_column(
        "event_participants",
        sa.Column("agreed_event_policy", sa.Boolean(), nullable=False, server_default=sa.text("false"), comment="이벤트 정책/취소 정책 동의 여부"),
    )
    op.add_column(
        "event_participants",
        sa.Column("application_status", sa.String(length=30), nullable=False, server_default="APPLIED", comment="APPLIED | APPROVED | REJECTED | CANCELLED"),
    )
    op.add_column(
        "event_participants",
        sa.Column("applicant_contact_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="신청 시점 신청자 연락처/이름 snapshot"),
    )
    op.create_index("ix_event_participants_application_status", "event_participants", ["application_status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_event_participants_application_status", table_name="event_participants")
    op.drop_column("event_participants", "applicant_contact_snapshot")
    op.drop_column("event_participants", "application_status")
    op.drop_column("event_participants", "agreed_event_policy")
    op.drop_column("event_participants", "agreed_rule_term_ids")
    op.drop_column("event_participants", "participant_message")
    op.drop_column("event_participants", "participant_count")
