"""Safe OCR processing metadata; no historical rejection backfill."""
from alembic import op
revision = "20261022120000"
down_revision = "20261020120000"
branch_labels = None
depends_on = None


def upgrade():
    # Idempotent for deployments whose older, unrelated migrations are deferred.
    op.execute("ALTER TABLE talent_verification_requests ADD COLUMN IF NOT EXISTS ocr_processing_state jsonb")
    op.execute("ALTER TABLE talent_verification_requests ADD COLUMN IF NOT EXISTS ocr_next_attempt_at timestamp without time zone")
    op.execute("CREATE INDEX IF NOT EXISTS ix_talent_verification_requests_ocr_next_attempt_at ON talent_verification_requests(ocr_next_attempt_at)")


def downgrade():
    op.drop_index("ix_talent_verification_requests_ocr_next_attempt_at", table_name="talent_verification_requests")
    op.drop_column("talent_verification_requests", "ocr_next_attempt_at")
    op.drop_column("talent_verification_requests", "ocr_processing_state")
