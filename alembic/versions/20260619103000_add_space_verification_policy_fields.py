"""add space verification policy fields

Revision ID: 20260619103000
Revises: 20260618173500
Create Date: 2026-06-19 10:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "20260619103000"
down_revision = "20260618173500"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE token_source ADD VALUE IF NOT EXISTS 'PEER_ENDORSEMENT_SUCCESS'")

    op.add_column(
        "spaces",
        sa.Column(
            "is_verified",
            sa.Boolean(),
            server_default="false",
            nullable=False,
            comment="공간 진위 검증 완료 여부",
        ),
    )
    op.add_column(
        "spaces",
        sa.Column(
            "verification_status",
            sa.String(length=30),
            server_default="UNVERIFIED",
            nullable=False,
            comment="공간 검증 상태: UNVERIFIED | REQUESTED | IN_REVIEW | APPROVED | REJECTED | EXPIRED | NEEDS_REVERIFICATION",
        ),
    )
    op.add_column("spaces", sa.Column("verified_at", sa.DateTime(), nullable=True, comment="공간 검증 승인 시각"))
    op.add_column("spaces", sa.Column("last_verification_request_id", sa.Integer(), nullable=True, comment="최근 공간 검증 요청 ID"))
    op.create_index(op.f("ix_spaces_is_verified"), "spaces", ["is_verified"], unique=False)
    op.create_index(op.f("ix_spaces_verification_status"), "spaces", ["verification_status"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_spaces_verification_status"), table_name="spaces")
    op.drop_index(op.f("ix_spaces_is_verified"), table_name="spaces")
    op.drop_column("spaces", "last_verification_request_id")
    op.drop_column("spaces", "verified_at")
    op.drop_column("spaces", "verification_status")
    op.drop_column("spaces", "is_verified")
    # PostgreSQL enum values cannot be dropped safely without recreating the type.
