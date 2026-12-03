"""add talent verification requests

Revision ID: 20260619162000
Revises: 20260619114500
Create Date: 2026-06-19 16:20:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260619162000"
down_revision = "20260619114500"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "talent_verification_requests",
        sa.Column("requester_user_id", sa.Integer(), nullable=False),
        sa.Column("user_talent_id", sa.Integer(), nullable=True),
        sa.Column("talent_id", sa.Integer(), nullable=True),
        sa.Column("talent_category", sa.String(length=80), nullable=True, comment="재능 카테고리"),
        sa.Column("talent_name", sa.String(length=200), nullable=False, comment="재능명 또는 직접 입력값"),
        sa.Column("verification_type", sa.String(length=30), nullable=False, comment="OFFICIAL | RELATION_BASED"),
        sa.Column("status", sa.String(length=30), server_default="REQUESTED", nullable=False, comment="REQUESTED | IN_REVIEW | APPROVED | REJECTED | CANCELLED | EXPIRED"),
        sa.Column("attachment_files", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="재능 검증 첨부 파일 목록"),
        sa.Column("portfolio_urls", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="포트폴리오 URL 목록"),
        sa.Column("request_note", sa.Text(), nullable=True, comment="요청자 메모"),
        sa.Column("share_token", sa.String(length=80), nullable=True, comment="관계 기반 검증 공유 토큰"),
        sa.Column("submitted_at", sa.DateTime(), nullable=False, comment="요청 제출 시각"),
        sa.Column("decided_at", sa.DateTime(), nullable=True, comment="최종 결정 시각"),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["requester_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["talent_id"], ["talents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_talent_id"], ["user_talents.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("share_token"),
    )
    op.create_index("idx_talent_verification_requests_requester", "talent_verification_requests", ["requester_user_id"], unique=False)
    op.create_index("idx_talent_verification_requests_user_talent", "talent_verification_requests", ["user_talent_id"], unique=False)
    op.create_index("idx_talent_verification_requests_talent", "talent_verification_requests", ["talent_id"], unique=False)
    op.create_index("idx_talent_verification_requests_status", "talent_verification_requests", ["status"], unique=False)
    op.create_index("idx_talent_verification_requests_share_token", "talent_verification_requests", ["share_token"], unique=False)
    op.create_index(op.f("ix_talent_verification_requests_created_at"), "talent_verification_requests", ["created_at"], unique=False)
    op.create_index(op.f("ix_talent_verification_requests_deleted_at"), "talent_verification_requests", ["deleted_at"], unique=False)

    op.create_table(
        "talent_verification_reviews",
        sa.Column("verification_request_id", sa.Integer(), nullable=False),
        sa.Column("reviewer_user_id", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(length=30), nullable=False, comment="APPROVE | REJECT | REQUEST_CHANGES"),
        sa.Column("review_comment", sa.Text(), nullable=True, comment="검증 의견"),
        sa.Column("endorsement_message", sa.Text(), nullable=True, comment="보증 메시지"),
        sa.Column("submitted_at", sa.DateTime(), nullable=False, comment="검토 제출 시각"),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["reviewer_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["verification_request_id"], ["talent_verification_requests.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("verification_request_id", "reviewer_user_id", name="uq_talent_verification_review_request_reviewer"),
    )
    op.create_index("idx_talent_verification_reviews_request", "talent_verification_reviews", ["verification_request_id"], unique=False)
    op.create_index("idx_talent_verification_reviews_reviewer", "talent_verification_reviews", ["reviewer_user_id"], unique=False)
    op.create_index("idx_talent_verification_reviews_decision", "talent_verification_reviews", ["decision"], unique=False)
    op.create_index(op.f("ix_talent_verification_reviews_created_at"), "talent_verification_reviews", ["created_at"], unique=False)
    op.create_index(op.f("ix_talent_verification_reviews_deleted_at"), "talent_verification_reviews", ["deleted_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_talent_verification_reviews_deleted_at"), table_name="talent_verification_reviews")
    op.drop_index(op.f("ix_talent_verification_reviews_created_at"), table_name="talent_verification_reviews")
    op.drop_index("idx_talent_verification_reviews_decision", table_name="talent_verification_reviews")
    op.drop_index("idx_talent_verification_reviews_reviewer", table_name="talent_verification_reviews")
    op.drop_index("idx_talent_verification_reviews_request", table_name="talent_verification_reviews")
    op.drop_table("talent_verification_reviews")

    op.drop_index(op.f("ix_talent_verification_requests_deleted_at"), table_name="talent_verification_requests")
    op.drop_index(op.f("ix_talent_verification_requests_created_at"), table_name="talent_verification_requests")
    op.drop_index("idx_talent_verification_requests_share_token", table_name="talent_verification_requests")
    op.drop_index("idx_talent_verification_requests_status", table_name="talent_verification_requests")
    op.drop_index("idx_talent_verification_requests_talent", table_name="talent_verification_requests")
    op.drop_index("idx_talent_verification_requests_user_talent", table_name="talent_verification_requests")
    op.drop_index("idx_talent_verification_requests_requester", table_name="talent_verification_requests")
    op.drop_table("talent_verification_requests")
