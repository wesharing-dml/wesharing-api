"""add event deliberation evidence submissions

Revision ID: 20260413123000
Revises: 20260327103000
Create Date: 2026-04-13 12:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "20260413123000"
down_revision: Union[str, Sequence[str], None] = "20260327103000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "event_deliberation_evidence_submissions",
        sa.Column("deliberation_id", sa.Integer(), nullable=False),
        sa.Column("submitter_user_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="SUBMITTED"),
        sa.Column("image_keys", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("action_note", sa.Text(), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["deliberation_id"], ["event_deliberations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["submitter_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("deliberation_id", "submitter_user_id", name="uq_event_delib_evidence_delib_submitter"),
    )
    op.create_index("idx_event_delib_evidence_deliberation", "event_deliberation_evidence_submissions", ["deliberation_id"], unique=False)
    op.create_index("idx_event_delib_evidence_submitter", "event_deliberation_evidence_submissions", ["submitter_user_id"], unique=False)
    op.create_index("idx_event_delib_evidence_status", "event_deliberation_evidence_submissions", ["status"], unique=False)
    op.create_index(op.f("ix_event_deliberation_evidence_submissions_created_at"), "event_deliberation_evidence_submissions", ["created_at"], unique=False)
    op.create_index(op.f("ix_event_deliberation_evidence_submissions_deleted_at"), "event_deliberation_evidence_submissions", ["deleted_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_event_deliberation_evidence_submissions_deleted_at"), table_name="event_deliberation_evidence_submissions")
    op.drop_index(op.f("ix_event_deliberation_evidence_submissions_created_at"), table_name="event_deliberation_evidence_submissions")
    op.drop_index("idx_event_delib_evidence_status", table_name="event_deliberation_evidence_submissions")
    op.drop_index("idx_event_delib_evidence_submitter", table_name="event_deliberation_evidence_submissions")
    op.drop_index("idx_event_delib_evidence_deliberation", table_name="event_deliberation_evidence_submissions")
    op.drop_table("event_deliberation_evidence_submissions")
