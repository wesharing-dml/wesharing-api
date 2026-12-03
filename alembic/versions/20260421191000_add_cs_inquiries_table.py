"""add cs inquiries table

Revision ID: 4e2a7b1c9d10
Revises: b7e4d1c2a9f0
Create Date: 2026-04-21 19:10:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "4e2a7b1c9d10"
down_revision: Union[str, None] = "b7e4d1c2a9f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "cs_inquiries",
        sa.Column("inquiry_type", sa.String(length=30), nullable=False, comment="문의 카테고리"),
        sa.Column("title", sa.String(length=200), nullable=False, comment="문의 제목"),
        sa.Column("content", sa.Text(), nullable=False, comment="문의 내용"),
        sa.Column("writer_user_id", sa.BigInteger(), nullable=False, comment="문의 작성자"),
        sa.Column(
            "inquiry_status",
            sa.String(length=30),
            nullable=False,
            server_default="RECEIVED",
            comment="문의 상태",
        ),
        sa.Column("cs_reply", sa.Text(), nullable=True, comment="CS 답변"),
        sa.Column("replied_at", sa.DateTime(), nullable=True, comment="답변 시각"),
        sa.Column("replied_by_user_id", sa.BigInteger(), nullable=True, comment="답변자 사용자 ID"),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("now()"),
            nullable=False,
            comment="생성 시각",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("now()"),
            nullable=False,
            comment="수정 시각",
        ),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["replied_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["writer_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index("ix_cs_inquiries_created_at", "cs_inquiries", ["created_at"], unique=False)
    op.create_index("ix_cs_inquiries_deleted_at", "cs_inquiries", ["deleted_at"], unique=False)
    op.create_index("ix_cs_inquiries_writer_user_id", "cs_inquiries", ["writer_user_id"], unique=False)
    op.create_index("ix_cs_inquiries_replied_by_user_id", "cs_inquiries", ["replied_by_user_id"], unique=False)
    op.create_index("idx_cs_inquiries_writer_created", "cs_inquiries", ["writer_user_id", "created_at"], unique=False)
    op.create_index("idx_cs_inquiries_type_status", "cs_inquiries", ["inquiry_type", "inquiry_status"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_cs_inquiries_type_status", table_name="cs_inquiries")
    op.drop_index("idx_cs_inquiries_writer_created", table_name="cs_inquiries")
    op.drop_index("ix_cs_inquiries_replied_by_user_id", table_name="cs_inquiries")
    op.drop_index("ix_cs_inquiries_writer_user_id", table_name="cs_inquiries")
    op.drop_index("ix_cs_inquiries_deleted_at", table_name="cs_inquiries")
    op.drop_index("ix_cs_inquiries_created_at", table_name="cs_inquiries")
    op.drop_table("cs_inquiries")

