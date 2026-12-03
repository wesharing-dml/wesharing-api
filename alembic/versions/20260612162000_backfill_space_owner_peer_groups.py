"""backfill space owner peer groups

Revision ID: 20260612162000
Revises: 20260612150000
Create Date: 2026-06-12 16:20:00.000000
"""
from alembic import op


revision = "20260612162000"
down_revision = "20260612150000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        WITH owner_spaces AS (
            SELECT
                s.id AS space_id,
                s.name AS space_name,
                s.space_type AS space_type,
                s.address AS address,
                CAST(regexp_replace(s.owner_id, '^u_', '') AS integer) AS owner_user_id
            FROM spaces s
            JOIN users u ON u.id = CAST(regexp_replace(s.owner_id, '^u_', '') AS integer)
            WHERE s.deleted_at IS NULL
              AND s.owner_id ~ '^u_[0-9]+$'
              AND u.deleted_at IS NULL
        ),
        inserted_groups AS (
            INSERT INTO peer_groups (
                space_id,
                created_by_user_id,
                group_name,
                group_type,
                description,
                tags,
                address,
                member_ids,
                max_members,
                current_member_count,
                can_approve_bookings,
                can_modify_rules,
                can_access_analytics,
                status,
                total_deliberations,
                successful_resolutions,
                notification_preferences,
                created_at,
                updated_at
            )
            SELECT
                os.space_id,
                os.owner_user_id,
                COALESCE(NULLIF(trim(os.space_name), ''), '공간') || ' 피어그룹',
                'SPACE_STEWARD',
                COALESCE(NULLIF(trim(os.space_name), ''), '공간') || ' 공간 운영/숙의 검토를 위한 기본 피어그룹입니다.',
                CASE
                    WHEN os.space_type IS NULL OR trim(os.space_type) = '' THEN '[]'::jsonb
                    ELSE jsonb_build_array(os.space_type)
                END,
                os.address,
                jsonb_build_object('user_ids', jsonb_build_array(os.owner_user_id)),
                10,
                1,
                true,
                true,
                false,
                'ACTIVE',
                0,
                0,
                '{"auto_created": true, "source": "space_create_backfill"}'::jsonb,
                now(),
                now()
            FROM owner_spaces os
            WHERE NOT EXISTS (
                SELECT 1
                FROM peer_groups pg
                WHERE pg.space_id = os.space_id
                  AND pg.created_by_user_id = os.owner_user_id
                  AND pg.deleted_at IS NULL
                  AND pg.status = 'ACTIVE'
            )
            RETURNING id, created_by_user_id
        )
        INSERT INTO peer_group_members (
            peer_group_id,
            user_id,
            role,
            status,
            created_at,
            updated_at
        )
        SELECT
            ig.id,
            ig.created_by_user_id,
            'ADMIN',
            'ACTIVE',
            now(),
            now()
        FROM inserted_groups ig
        ON CONFLICT (peer_group_id, user_id) DO UPDATE SET
            role = 'ADMIN',
            status = 'ACTIVE',
            deleted_at = NULL,
            updated_at = now()
        """
    )

    op.execute(
        """
        INSERT INTO peer_group_members (
            peer_group_id,
            user_id,
            role,
            status,
            created_at,
            updated_at
        )
        SELECT
            pg.id,
            pg.created_by_user_id,
            'ADMIN',
            'ACTIVE',
            now(),
            now()
        FROM peer_groups pg
        WHERE pg.deleted_at IS NULL
          AND pg.status = 'ACTIVE'
          AND pg.space_id IS NOT NULL
          AND pg.created_by_user_id IS NOT NULL
          AND NOT EXISTS (
              SELECT 1
              FROM peer_group_members pgm
              WHERE pgm.peer_group_id = pg.id
                AND pgm.user_id = pg.created_by_user_id
                AND pgm.deleted_at IS NULL
          )
        ON CONFLICT (peer_group_id, user_id) DO UPDATE SET
            role = 'ADMIN',
            status = 'ACTIVE',
            deleted_at = NULL,
            updated_at = now()
        """
    )

    op.execute(
        """
        WITH active_member_counts AS (
            SELECT
                peer_group_id,
                count(*)::integer AS active_count
            FROM peer_group_members
            WHERE deleted_at IS NULL
              AND status = 'ACTIVE'
            GROUP BY peer_group_id
        ),
        member_snapshots AS (
            SELECT
                pg.id,
                jsonb_build_object(
                    'user_ids',
                    (
                        SELECT jsonb_agg(unique_ids.user_id ORDER BY unique_ids.user_id)
                        FROM (
                            SELECT DISTINCT merged_ids.user_id
                            FROM (
                                SELECT jsonb_array_elements_text(
                                    CASE
                                        WHEN jsonb_typeof(pg.member_ids->'user_ids') = 'array'
                                        THEN pg.member_ids->'user_ids'
                                        ELSE '[]'::jsonb
                                    END
                                )::integer AS user_id
                                UNION ALL
                                SELECT pg.created_by_user_id AS user_id
                            ) merged_ids
                            WHERE merged_ids.user_id IS NOT NULL
                        ) unique_ids
                    )
                ) AS member_ids,
                GREATEST(COALESCE(amc.active_count, 0), 1) AS current_member_count
            FROM peer_groups pg
            LEFT JOIN active_member_counts amc ON amc.peer_group_id = pg.id
            WHERE pg.deleted_at IS NULL
              AND pg.status = 'ACTIVE'
              AND pg.space_id IS NOT NULL
              AND pg.created_by_user_id IS NOT NULL
        )
        UPDATE peer_groups pg
        SET
            member_ids = ms.member_ids,
            current_member_count = ms.current_member_count,
            updated_at = now()
        FROM member_snapshots ms
        WHERE pg.id = ms.id
          AND (
              pg.member_ids IS DISTINCT FROM ms.member_ids
              OR COALESCE(pg.current_member_count, 0) != ms.current_member_count
          )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM peer_group_members pgm
        USING peer_groups pg
        WHERE pgm.peer_group_id = pg.id
          AND pg.created_by_user_id = pgm.user_id
          AND pg.notification_preferences->>'auto_created' = 'true'
          AND pg.notification_preferences->>'source' = 'space_create_backfill'
        """
    )
    op.execute(
        """
        DELETE FROM peer_groups
        WHERE notification_preferences->>'auto_created' = 'true'
          AND notification_preferences->>'source' = 'space_create_backfill'
        """
    )
