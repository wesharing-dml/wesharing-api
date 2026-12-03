"""add space rule revision versions

Revision ID: 20260821190000
Revises: 20260819093000
Create Date: 2026-08-21 19:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260821190000"
down_revision = "20260819093000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("space_rule_sets", sa.Column("owner_edit_base_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True))

    op.add_column("space_rule_set_histories", sa.Column("major_version", sa.Integer(), nullable=True))
    op.add_column("space_rule_set_histories", sa.Column("minor_version", sa.Integer(), nullable=True))
    op.add_column("space_rule_set_histories", sa.Column("parent_revision_id", sa.BigInteger(), nullable=True))
    op.add_column("space_rule_set_histories", sa.Column("change_type", sa.String(length=30), nullable=True))
    op.add_column("space_rule_set_histories", sa.Column("created_by_user_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_space_rule_set_histories_parent_revision",
        "space_rule_set_histories",
        "space_rule_set_histories",
        ["parent_revision_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_space_rule_set_histories_created_by_user",
        "space_rule_set_histories",
        "users",
        ["created_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_space_rule_set_histories_version",
        "space_rule_set_histories",
        ["space_rule_set_id", "major_version", "minor_version"],
        unique=False,
    )
    op.create_index(
        "ix_space_rule_set_histories_parent_revision_id",
        "space_rule_set_histories",
        ["parent_revision_id"],
        unique=False,
    )
    op.create_index(
        "ix_space_rule_set_histories_created_by_user_id",
        "space_rule_set_histories",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_unique_constraint(
        "uq_space_rule_set_histories_version",
        "space_rule_set_histories",
        ["space_rule_set_id", "major_version", "minor_version"],
    )

    # 기존 기록에는 변경 원본을 판별할 데이터가 없으므로 수정하지 않는다.
    # 활성 규칙마다 현재 상태를 기준선(INITIAL v1.0)으로 1건 생성한다.
    op.execute(
        """
        INSERT INTO space_rule_set_histories (
            space_rule_set_id,
            before,
            after,
            major_version,
            minor_version,
            parent_revision_id,
            change_type,
            created_by_user_id,
            created_at,
            updated_at
        )
        SELECT
            rule_set.id,
            NULL,
            jsonb_build_object(
                'status', rule_set.status,
                'registration_stage', rule_set.registration_stage,
                'is_active', rule_set.is_active,
                'outcome_description', rule_set.outcome_description,
                'admin_rules', rule_set.admin_rules
            ),
            1,
            0,
            NULL,
            'INITIAL',
            CASE
                WHEN space.owner_id ~ '^u_[0-9]+$' THEN substring(space.owner_id from 3)::bigint
                ELSE NULL
            END,
            NOW(),
            NOW()
        FROM space_rule_sets AS rule_set
        JOIN spaces AS space ON space.id = rule_set.space_id
        WHERE rule_set.deleted_at IS NULL
          AND rule_set.is_active IS TRUE
          AND NOT EXISTS (
              SELECT 1
              FROM space_rule_set_histories AS history
              WHERE history.space_rule_set_id = rule_set.id
                AND history.change_type = 'INITIAL'
          )
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM space_rule_set_histories WHERE change_type = 'INITIAL'")
    op.drop_constraint("uq_space_rule_set_histories_version", "space_rule_set_histories", type_="unique")
    op.drop_index("ix_space_rule_set_histories_created_by_user_id", table_name="space_rule_set_histories")
    op.drop_index("ix_space_rule_set_histories_parent_revision_id", table_name="space_rule_set_histories")
    op.drop_index("idx_space_rule_set_histories_version", table_name="space_rule_set_histories")
    op.drop_constraint("fk_space_rule_set_histories_created_by_user", "space_rule_set_histories", type_="foreignkey")
    op.drop_constraint("fk_space_rule_set_histories_parent_revision", "space_rule_set_histories", type_="foreignkey")
    op.drop_column("space_rule_set_histories", "created_by_user_id")
    op.drop_column("space_rule_set_histories", "change_type")
    op.drop_column("space_rule_set_histories", "parent_revision_id")
    op.drop_column("space_rule_set_histories", "minor_version")
    op.drop_column("space_rule_set_histories", "major_version")
    op.drop_column("space_rule_sets", "owner_edit_base_snapshot")
