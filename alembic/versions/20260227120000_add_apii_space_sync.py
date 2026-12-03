"""add apii_space_id on spaces and space_sync_logs table (API&I 연동)

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-02-27 12:00:00

- spaces.apii_space_id: 에이피아이앤디(API&I) 쪽 space_id 저장
- space_sync_logs: 우리 트랜잭션 성공 후 API&I 호출 실패 시 로그
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "a7b8c9d0e1f2"
down_revision: Union[str, Sequence[str], None] = "f6a7b8c9d0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("spaces", sa.Column("apii_space_id", sa.String(), nullable=True, comment="API&I(에이피아이앤디) space_id"))
    op.create_index("idx_spaces_apii_space_id", "spaces", ["apii_space_id"], unique=False)

    op.create_table(
        "space_sync_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("space_id", sa.Integer(), nullable=False, comment="우리 공간 id"),
        sa.Column("operation", sa.String(20), nullable=False, comment="create | update | delete"),
        sa.Column("request_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="API&I로 보낸 요청 본문(일부)"),
        sa.Column("response_status", sa.Integer(), nullable=True, comment="HTTP 상태 코드"),
        sa.Column("response_body", sa.Text(), nullable=True, comment="응답 본문(에러 시)"),
        sa.Column("error_message", sa.Text(), nullable=True, comment="예외/에러 메시지"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_space_sync_logs_space_id", "space_sync_logs", ["space_id"], unique=False)
    op.create_index("idx_space_sync_logs_operation", "space_sync_logs", ["operation"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_space_sync_logs_operation", table_name="space_sync_logs")
    op.drop_index("idx_space_sync_logs_space_id", table_name="space_sync_logs")
    op.drop_table("space_sync_logs")
    op.drop_index("idx_spaces_apii_space_id", table_name="spaces")
    op.drop_column("spaces", "apii_space_id")
