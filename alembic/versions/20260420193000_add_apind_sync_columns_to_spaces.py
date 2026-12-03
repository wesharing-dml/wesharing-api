"""add APind sync state columns to spaces

Revision ID: b7e4d1c2a9f0
Revises: 9c3c6d1a7b21
Create Date: 2026-04-20 19:30:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b7e4d1c2a9f0"
down_revision: Union[str, Sequence[str], None] = "9c3c6d1a7b21"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "spaces",
        sa.Column(
            "apind_sync_status",
            sa.String(length=20),
            nullable=False,
            server_default="SKIPPED",
            comment="APind 동기화 상태: SKIPPED | PENDING | RETRYING | SYNCED | FAILED",
        ),
    )
    op.add_column(
        "spaces",
        sa.Column(
            "apind_last_operation",
            sa.String(length=20),
            nullable=True,
            comment="마지막 APind 동기화 작업: create | update | delete",
        ),
    )
    op.add_column(
        "spaces",
        sa.Column(
            "apind_retry_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
            comment="APind 동기화 재시도 횟수",
        ),
    )
    op.add_column(
        "spaces",
        sa.Column(
            "apind_last_attempt_at",
            sa.DateTime(),
            nullable=True,
            comment="마지막 APind 동기화 시도 시각",
        ),
    )
    op.add_column(
        "spaces",
        sa.Column(
            "apind_last_success_at",
            sa.DateTime(),
            nullable=True,
            comment="마지막 APind 동기화 성공 시각",
        ),
    )
    op.add_column(
        "spaces",
        sa.Column(
            "apind_last_error",
            sa.Text(),
            nullable=True,
            comment="마지막 APind 동기화 실패 사유",
        ),
    )

    op.create_index("idx_spaces_apind_sync_status", "spaces", ["apind_sync_status"], unique=False)
    op.create_index("idx_spaces_apind_last_attempt_at", "spaces", ["apind_last_attempt_at"], unique=False)

    op.execute(
        """
        UPDATE spaces
           SET apind_sync_status = CASE
               WHEN deleted_at IS NOT NULL THEN 'SKIPPED'
               WHEN status = 'completed' THEN 'PENDING'
               ELSE 'SKIPPED'
           END
        """
    )


def downgrade() -> None:
    op.drop_index("idx_spaces_apind_last_attempt_at", table_name="spaces")
    op.drop_index("idx_spaces_apind_sync_status", table_name="spaces")
    op.drop_column("spaces", "apind_last_error")
    op.drop_column("spaces", "apind_last_success_at")
    op.drop_column("spaces", "apind_last_attempt_at")
    op.drop_column("spaces", "apind_retry_count")
    op.drop_column("spaces", "apind_last_operation")
    op.drop_column("spaces", "apind_sync_status")

