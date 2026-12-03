"""seed event participation terms

Revision ID: 20260612113000
Revises: 20260611154000
Create Date: 2026-06-12 11:30:00.000000
"""
from alembic import op


revision = "20260612113000"
down_revision = "20260611154000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        SELECT setval(
            pg_get_serial_sequence('terms', 'id'),
            GREATEST(COALESCE((SELECT MAX(id) FROM terms), 0), 1),
            true
        )
        """
    )
    op.execute(
        """
        INSERT INTO terms (
            term_key,
            term_type,
            category,
            title,
            content,
            is_required,
            is_active,
            sort_order,
            metadata_json
        )
        VALUES
            (
                'event_participation_space_rules',
                'EVENT_PARTICIPATION',
                'PARTICIPATION_RULE',
                '공간 이용 수칙 및 안전 수칙을 확인했습니다.',
                '공간에서 안내한 이용 시간, 출입 방법, 안전 수칙, 소음 기준, 정리 및 원상복구 기준을 확인하고 준수합니다.',
                true,
                true,
                0,
                '{"group": "space_rules"}'::jsonb
            ),
            (
                'event_participation_event_rules',
                'EVENT_PARTICIPATION',
                'PARTICIPATION_RULE',
                '이벤트 운영 규칙 및 정리 규칙을 확인했습니다.',
                '이벤트 제안 및 승인 과정에서 확정된 운영 규칙, 정리 기준, 조정안 또는 조건부 허가 사항을 확인하고 준수합니다.',
                true,
                true,
                1,
                '{"group": "event_rules"}'::jsonb
            )
        ON CONFLICT (term_key) DO UPDATE SET
            term_type = EXCLUDED.term_type,
            category = EXCLUDED.category,
            title = EXCLUDED.title,
            content = EXCLUDED.content,
            is_required = EXCLUDED.is_required,
            is_active = EXCLUDED.is_active,
            sort_order = EXCLUDED.sort_order,
            metadata_json = EXCLUDED.metadata_json,
            updated_at = now()
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM terms
        WHERE term_key IN (
            'event_participation_space_rules',
            'event_participation_event_rules'
        )
        """
    )
