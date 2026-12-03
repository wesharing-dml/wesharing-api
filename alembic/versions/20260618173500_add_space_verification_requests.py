"""add space verification requests

Revision ID: 20260618173500
Revises: 20260616113000
Create Date: 2026-06-18 17:35:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260618173500"
down_revision = "20260616113000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "space_verification_requests",
        sa.Column("space_id", sa.Integer(), nullable=False),
        sa.Column("requester_user_id", sa.Integer(), nullable=False),
        sa.Column("verification_type", sa.String(length=30), nullable=False, comment="OFFICIAL | RELATION_BASED"),
        sa.Column("status", sa.String(length=30), server_default="REQUESTED", nullable=False, comment="REQUESTED | IN_REVIEW | APPROVED | REJECTED | CANCELLED"),
        sa.Column("attachment_files", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="검증 요청 첨부 파일 목록"),
        sa.Column("request_note", sa.Text(), nullable=True, comment="요청자 메모"),
        sa.Column("submitted_at", sa.DateTime(), nullable=False, comment="요청 제출 시각"),
        sa.Column("decided_at", sa.DateTime(), nullable=True, comment="최종 결정 시각"),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["requester_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["space_id"], ["spaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_space_verification_requests_requester", "space_verification_requests", ["requester_user_id"], unique=False)
    op.create_index("idx_space_verification_requests_space", "space_verification_requests", ["space_id"], unique=False)
    op.create_index("idx_space_verification_requests_status", "space_verification_requests", ["status"], unique=False)
    op.create_index(op.f("ix_space_verification_requests_created_at"), "space_verification_requests", ["created_at"], unique=False)
    op.create_index(op.f("ix_space_verification_requests_deleted_at"), "space_verification_requests", ["deleted_at"], unique=False)

    op.create_table(
        "space_verification_reviews",
        sa.Column("verification_request_id", sa.Integer(), nullable=False),
        sa.Column("reviewer_user_id", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(length=30), nullable=False, comment="APPROVE | REJECT | REQUEST_CHANGES"),
        sa.Column("management_checks", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="위치/운영/사진 등 공간 관리 여부 확인 항목"),
        sa.Column("review_comment", sa.Text(), nullable=True, comment="검증 의견"),
        sa.Column("endorsement_opt_in", sa.Boolean(), server_default="false", nullable=False, comment="보증 선택 여부"),
        sa.Column("submitted_at", sa.DateTime(), nullable=False, comment="검토 제출 시각"),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["reviewer_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["verification_request_id"], ["space_verification_requests.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("verification_request_id", "reviewer_user_id", name="uq_space_verification_review_request_reviewer"),
    )
    op.create_index("idx_space_verification_reviews_decision", "space_verification_reviews", ["decision"], unique=False)
    op.create_index("idx_space_verification_reviews_request", "space_verification_reviews", ["verification_request_id"], unique=False)
    op.create_index("idx_space_verification_reviews_reviewer", "space_verification_reviews", ["reviewer_user_id"], unique=False)
    op.create_index(op.f("ix_space_verification_reviews_created_at"), "space_verification_reviews", ["created_at"], unique=False)
    op.create_index(op.f("ix_space_verification_reviews_deleted_at"), "space_verification_reviews", ["deleted_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_space_verification_reviews_deleted_at"), table_name="space_verification_reviews")
    op.drop_index(op.f("ix_space_verification_reviews_created_at"), table_name="space_verification_reviews")
    op.drop_index("idx_space_verification_reviews_reviewer", table_name="space_verification_reviews")
    op.drop_index("idx_space_verification_reviews_request", table_name="space_verification_reviews")
    op.drop_index("idx_space_verification_reviews_decision", table_name="space_verification_reviews")
    op.drop_table("space_verification_reviews")

    op.drop_index(op.f("ix_space_verification_requests_deleted_at"), table_name="space_verification_requests")
    op.drop_index(op.f("ix_space_verification_requests_created_at"), table_name="space_verification_requests")
    op.drop_index("idx_space_verification_requests_status", table_name="space_verification_requests")
    op.drop_index("idx_space_verification_requests_space", table_name="space_verification_requests")
    op.drop_index("idx_space_verification_requests_requester", table_name="space_verification_requests")
    op.drop_table("space_verification_requests")
