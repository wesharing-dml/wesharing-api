"""add peer group members and general deliberation tables

Revision ID: 20260317120000
Revises: 20260313110000
Create Date: 2026-03-17 12:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260317120000"
down_revision: Union[str, Sequence[str], None] = "20260313110000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("peer_groups", sa.Column("tags", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="피어그룹 태그 목록"))
    op.add_column("peer_groups", sa.Column("address", sa.String(length=255), nullable=True, comment="피어그룹 주소"))

    op.create_table(
        "peer_group_members",
        sa.Column("peer_group_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=30), nullable=False, server_default="MEMBER"),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="ACTIVE"),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["peer_group_id"], ["peer_groups.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("peer_group_id", "user_id", name="uq_peer_group_members_peer_group_user"),
    )
    op.create_index("idx_peer_group_members_peer_group_id", "peer_group_members", ["peer_group_id"], unique=False)
    op.create_index("idx_peer_group_members_user_id", "peer_group_members", ["user_id"], unique=False)
    op.create_index("ix_peer_group_members_created_at", "peer_group_members", ["created_at"], unique=False)
    op.create_index("ix_peer_group_members_deleted_at", "peer_group_members", ["deleted_at"], unique=False)

    op.create_table(
        "event_deliberation_peer_groups",
        sa.Column("deliberation_id", sa.Integer(), nullable=False),
        sa.Column("peer_group_id", sa.Integer(), nullable=False),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["deliberation_id"], ["event_deliberations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["peer_group_id"], ["peer_groups.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("deliberation_id", "peer_group_id", name="uq_event_delib_peer_groups_delib_group"),
    )
    op.create_index("idx_event_delib_peer_groups_deliberation_id", "event_deliberation_peer_groups", ["deliberation_id"], unique=False)
    op.create_index("idx_event_delib_peer_groups_peer_group_id", "event_deliberation_peer_groups", ["peer_group_id"], unique=False)
    op.create_index("ix_event_deliberation_peer_groups_created_at", "event_deliberation_peer_groups", ["created_at"], unique=False)
    op.create_index("ix_event_deliberation_peer_groups_deleted_at", "event_deliberation_peer_groups", ["deleted_at"], unique=False)

    op.create_table(
        "event_deliberation_peer_opinions",
        sa.Column("deliberation_id", sa.Integer(), nullable=False),
        sa.Column("peer_group_id", sa.Integer(), nullable=True),
        sa.Column("peer_user_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="DRAFT"),
        sa.Column("draft_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("submitted_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="ID"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="생성 시각"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False, comment="수정 시각"),
        sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="삭제 시각"),
        sa.ForeignKeyConstraint(["deliberation_id"], ["event_deliberations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["peer_group_id"], ["peer_groups.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["peer_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("deliberation_id", "peer_user_id", name="uq_event_delib_peer_opinions_delib_user"),
    )
    op.create_index("idx_event_delib_peer_opinions_delib_status", "event_deliberation_peer_opinions", ["deliberation_id", "status"], unique=False)
    op.create_index("idx_event_delib_peer_opinions_user_id", "event_deliberation_peer_opinions", ["peer_user_id"], unique=False)
    op.create_index("ix_event_deliberation_peer_opinions_created_at", "event_deliberation_peer_opinions", ["created_at"], unique=False)
    op.create_index("ix_event_deliberation_peer_opinions_deleted_at", "event_deliberation_peer_opinions", ["deleted_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_event_deliberation_peer_opinions_deleted_at", table_name="event_deliberation_peer_opinions")
    op.drop_index("ix_event_deliberation_peer_opinions_created_at", table_name="event_deliberation_peer_opinions")
    op.drop_index("idx_event_delib_peer_opinions_user_id", table_name="event_deliberation_peer_opinions")
    op.drop_index("idx_event_delib_peer_opinions_delib_status", table_name="event_deliberation_peer_opinions")
    op.drop_table("event_deliberation_peer_opinions")

    op.drop_index("ix_event_deliberation_peer_groups_deleted_at", table_name="event_deliberation_peer_groups")
    op.drop_index("ix_event_deliberation_peer_groups_created_at", table_name="event_deliberation_peer_groups")
    op.drop_index("idx_event_delib_peer_groups_peer_group_id", table_name="event_deliberation_peer_groups")
    op.drop_index("idx_event_delib_peer_groups_deliberation_id", table_name="event_deliberation_peer_groups")
    op.drop_table("event_deliberation_peer_groups")

    op.drop_index("ix_peer_group_members_deleted_at", table_name="peer_group_members")
    op.drop_index("ix_peer_group_members_created_at", table_name="peer_group_members")
    op.drop_index("idx_peer_group_members_user_id", table_name="peer_group_members")
    op.drop_index("idx_peer_group_members_peer_group_id", table_name="peer_group_members")
    op.drop_table("peer_group_members")

    op.drop_column("peer_groups", "address")
    op.drop_column("peer_groups", "tags")
