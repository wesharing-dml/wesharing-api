"""Preserve the original APIND proposal ID on a DML operating review."""
from alembic import op

revision = "20261020120000"
down_revision = "20261019180000"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE operating_rule_proposals ADD COLUMN IF NOT EXISTS apind_proposal_id varchar(255)")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_operating_rule_proposals_apind_proposal_id ON operating_rule_proposals(apind_proposal_id)")


def downgrade():
    raise RuntimeError("Preserve original proposal links and decision history; use a forward migration")
