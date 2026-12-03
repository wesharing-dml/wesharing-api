"""Preserve withdrawn business submissions without treating them as reviewed."""
from alembic import op

revision = "20261015153000"
down_revision = "20261014180000"
branch_labels = None
depends_on = None

UPGRADE_SQL = (
    "ALTER TABLE provider_business_submissions DROP CONSTRAINT ck_provider_business_status",
    "ALTER TABLE provider_business_submissions ADD CONSTRAINT ck_provider_business_status CHECK(status IN ('PENDING','VERIFIED','NEEDS_CHANGES','WITHDRAWN'))",
)


def upgrade():
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade():
    raise RuntimeError("Preserve withdrawn submission history; do not remove its allowed state")
