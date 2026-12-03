"""Operating facts, reference scores, atomic item decisions and food policy transition."""
from alembic import op
from sqlalchemy import text

revision = "20261019180000"
down_revision = "20261015153000"
branch_labels = None
depends_on = None


def upgrade_connection(connection):
    from app.models.operating_history import (
        OperatingCase, OperatingCaseRevision, OperatingDecision, OperatingEvaluation,
        OperatingFoodNotice, OperatingOutbox, OperatingRuleProposal,
    )
    connection.execute(text("ALTER TABLE events ADD COLUMN IF NOT EXISTS submitted_rule_snapshot jsonb"))
    connection.execute(text("ALTER TABLE events ADD COLUMN IF NOT EXISTS approved_operation_conditions jsonb"))
    connection.execute(text("ALTER TABLE events ADD COLUMN IF NOT EXISTS rule_submission_history jsonb"))
    for model in (OperatingCase, OperatingCaseRevision, OperatingEvaluation, OperatingRuleProposal,
                  OperatingDecision, OperatingFoodNotice, OperatingOutbox):
        model.__table__.create(connection, checkfirst=True)


def upgrade():
    upgrade_connection(op.get_bind())


def downgrade():
    raise RuntimeError("Preserve application snapshots and rule decision history; use a forward migration")
