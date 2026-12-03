"""add peer group invitation fields

Revision ID: 20260515172000
Revises: c4b7f6a9d321
Create Date: 2026-05-15 17:20:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260515172000"
down_revision: Union[str, Sequence[str], None] = "c4b7f6a9d321"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "peer_group_join_requests",
        sa.Column("request_type", sa.String(length=30), nullable=False, server_default="JOIN_REQUEST"),
    )
    op.add_column(
        "peer_group_join_requests",
        sa.Column("requested_role", sa.String(length=30), nullable=False, server_default="MEMBER"),
    )
    op.add_column(
        "peer_group_join_requests",
        sa.Column("invited_by_user_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_pg_join_requests_invited_by_user_id_users",
        "peer_group_join_requests",
        "users",
        ["invited_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_pg_join_requests_request_type", "peer_group_join_requests", ["request_type"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_pg_join_requests_request_type", table_name="peer_group_join_requests")
    op.drop_constraint("fk_pg_join_requests_invited_by_user_id_users", "peer_group_join_requests", type_="foreignkey")
    op.drop_column("peer_group_join_requests", "invited_by_user_id")
    op.drop_column("peer_group_join_requests", "requested_role")
    op.drop_column("peer_group_join_requests", "request_type")
