"""add peer group join requests and creator field

Revision ID: 20260327103000
Revises: 20260325152000
Create Date: 2026-03-27 10:30:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260327103000"
down_revision: Union[str, Sequence[str], None] = "20260325152000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("peer_groups", sa.Column("created_by_user_id", sa.Integer(), nullable=True, comment="피어그룹 생성자 user id"))
    op.create_foreign_key(
        "fk_peer_groups_created_by_user_id_users",
        "peer_groups",
        "users",
        ["created_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_peer_groups_created_by_user_id", "peer_groups", ["created_by_user_id"], unique=False)

    op.create_table(
        "peer_group_join_requests",
        sa.Column("peer_group_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="PENDING"),
        sa.Column("motivation", sa.Text(), nullable=True),
        sa.Column("skills", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("review_comment", sa.Text(), nullable=True),
        sa.Column("reviewed_by_user_id", sa.Integer(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["peer_group_id"], ["peer_groups.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewed_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_pg_join_requests_peer_group", "peer_group_join_requests", ["peer_group_id"], unique=False)
    op.create_index("idx_pg_join_requests_user", "peer_group_join_requests", ["user_id"], unique=False)
    op.create_index("idx_pg_join_requests_status", "peer_group_join_requests", ["status"], unique=False)
    op.create_index("ix_peer_group_join_requests_created_at", "peer_group_join_requests", ["created_at"], unique=False)
    op.create_index("ix_peer_group_join_requests_deleted_at", "peer_group_join_requests", ["deleted_at"], unique=False)

    op.execute(
        """
        UPDATE peer_groups pg
        SET created_by_user_id = p.user_id
        FROM (
            SELECT DISTINCT ON (peer_group_id) peer_group_id, user_id
            FROM peer_group_members
            WHERE deleted_at IS NULL
              AND status = 'ACTIVE'
              AND role IN ('ADMIN', 'LEADER')
            ORDER BY peer_group_id, id
        ) p
        WHERE pg.id = p.peer_group_id
          AND pg.created_by_user_id IS NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ix_peer_group_join_requests_deleted_at", table_name="peer_group_join_requests")
    op.drop_index("ix_peer_group_join_requests_created_at", table_name="peer_group_join_requests")
    op.drop_index("idx_pg_join_requests_status", table_name="peer_group_join_requests")
    op.drop_index("idx_pg_join_requests_user", table_name="peer_group_join_requests")
    op.drop_index("idx_pg_join_requests_peer_group", table_name="peer_group_join_requests")
    op.drop_table("peer_group_join_requests")

    op.drop_index("idx_peer_groups_created_by_user_id", table_name="peer_groups")
    op.drop_constraint("fk_peer_groups_created_by_user_id_users", "peer_groups", type_="foreignkey")
    op.drop_column("peer_groups", "created_by_user_id")

