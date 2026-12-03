"""auto accept pending badges

Revision ID: 20260529103000
Revises: 20260515172000
Create Date: 2026-05-29 10:30:00
"""

from typing import Sequence, Union

from alembic import op


revision: str = "20260529103000"
down_revision: Union[str, Sequence[str], None] = "20260515172000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE user_badges
        SET status = 'EARNED',
            earned_at = COALESCE(earned_at, created_at, now()),
            is_visible_on_profile = true,
            revoked_at = NULL,
            updated_at = now()
        WHERE status = 'PENDING_ACCEPTANCE'
          AND deleted_at IS NULL
        """
    )
    op.execute(
        """
        UPDATE push_notifications
        SET title = CASE
                WHEN notification_type = 'BADGE_EARNED' THEN '새 뱃지를 획득했습니다'
                ELSE title
            END,
            body = CASE
                WHEN notification_type = 'BADGE_EARNED'
                     AND body LIKE '%수락하고 프로필에 표시할지 선택%'
                THEN replace(body, ' 배지를 수락하고 프로필에 표시할지 선택해 보세요.', ' 배지를 획득했습니다. 프로필에서 확인해 보세요.')
                ELSE body
            END,
            payload = CASE
                WHEN payload IS NULL THEN jsonb_build_object('action_code', 'BADGE_EARNED')
                ELSE jsonb_set(payload, '{action_code}', to_jsonb('BADGE_EARNED'::text), true)
            END,
            updated_at = now()
        WHERE deleted_at IS NULL
          AND (
            notification_type = 'BADGE_EARNED'
            OR category = 'badge_management'
            OR target_endpoint = '/api/badges/me'
          )
          AND COALESCE(payload ->> 'action_code', 'BADGE_ACCEPT_REQUIRED') = 'BADGE_ACCEPT_REQUIRED'
        """
    )


def downgrade() -> None:
    # The current product policy has removed badge acceptance, so this data migration
    # is intentionally not reversible without losing user-visible earned state.
    pass
