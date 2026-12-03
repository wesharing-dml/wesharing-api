"""Preserve deleted users; enforce uniqueness only among non-deleted accounts."""

from alembic import op
from sqlalchemy import text

revision = "20261025100000"
down_revision = "20261022120000"
branch_labels = None
depends_on = None
PROVIDERS = ("kakao", "naver", "google", "apple")


def upgrade():
    db = op.get_bind()
    db.execute(text("SET LOCAL lock_timeout = '5s'"))
    db.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
    known = {"ix_users_" + provider + "_account_id" for provider in PROVIDERS}
    globals_found = (
        db.execute(
            text(r"""
        SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
        WHERE i.indrelid='users'::regclass AND i.indisunique AND NOT i.indisprimary
          AND i.indpred IS NULL
          AND (EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid=i.indrelid
               AND a.attnum=ANY(i.indkey) AND a.attname IN
               ('email','kakao_account_id','google_account_id','naver_account_id','apple_account_id'))
               OR pg_get_indexdef(i.indexrelid) ~ '\memail\M')
    """)
        )
        .scalars()
        .all()
    )
    if set(globals_found) - known:
        raise RuntimeError("Unexpected global identity uniqueness requires schema review; no rows were changed")
    # Transactional DDL: block concurrent writes during validation/index replacement.
    for expression in ["lower(btrim(email))"] + [p + "_account_id" for p in PROVIDERS]:
        duplicate = db.execute(
            text(f"SELECT 1 FROM users WHERE deleted_at IS NULL AND {expression} IS NOT NULL GROUP BY {expression} HAVING count(*)>1 LIMIT 1")
        ).first()
        if duplicate:
            raise RuntimeError("Active identity duplicates require explicit remediation; no rows were changed")
    for provider in PROVIDERS:
        # Original migrations/ORM create unique indexes, not account-row mutations.
        op.drop_index("ix_users_" + provider + "_account_id", table_name="users")
        op.create_index(
            "ix_users_" + provider + "_account_id", "users", [provider + "_account_id"], unique=True, postgresql_where=text("deleted_at IS NULL")
        )
    op.create_index(
        "ux_users_active_email",
        "users",
        [text("lower(btrim(email))")],
        unique=True,
        postgresql_where=text("deleted_at IS NULL AND email IS NOT NULL"),
    )


def downgrade():
    db = op.get_bind()
    db.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
    for provider in PROVIDERS:
        duplicate = db.execute(
            text(f"SELECT 1 FROM users WHERE {provider}_account_id IS NOT NULL GROUP BY {provider}_account_id HAVING count(*)>1 LIMIT 1")
        ).first()
        if duplicate:
            raise RuntimeError("Historical rejoin identities cannot fit global uniqueness; downgrade refused without data changes")
    op.drop_index("ux_users_active_email", table_name="users")
    for provider in PROVIDERS:
        op.drop_index("ix_users_" + provider + "_account_id", table_name="users")
        op.create_index("ix_users_" + provider + "_account_id", "users", [provider + "_account_id"], unique=True)
