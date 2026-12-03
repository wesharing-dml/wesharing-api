"""Apply the confirmed provider risk-surcharge allocation policy.

Only unresolved allocations change; captured prices and payouts stay immutable.
"""

from alembic import op

revision = "20261008140000"
down_revision = "20261007180000"
branch_labels = None
depends_on = None


def upgrade():
    # Use the same provider lock as capture, reconciliation and administrator actions.
    op.execute("""SELECT id FROM users WHERE id IN (
        SELECT provider_user_id FROM provider_payment_snapshots WHERE risk_recipient='UNASSIGNED'
    ) ORDER BY id FOR UPDATE""")
    op.execute("""WITH assigned AS (
        UPDATE provider_payment_snapshots SET risk_recipient='PROVIDER', updated_at=now()
        WHERE risk_recipient='UNASSIGNED'
        RETURNING id, provider_user_id
    ) INSERT INTO provider_audit_logs(provider_user_id,action,record_type,record_id,details)
      SELECT provider_user_id,'ASSIGN_RISK_RECIPIENT','provider_payment_snapshot',id,
        '{"from":"UNASSIGNED","to":"PROVIDER","source":"20261008140000",
          "reason":"2026-10-08 기획 확정: 리스크 추가요금 공간 제공자 귀속"}'::jsonb
      FROM assigned""")
    op.execute("ALTER TABLE provider_payment_snapshots ALTER COLUMN risk_recipient SET DEFAULT 'PROVIDER'")


def downgrade():
    raise RuntimeError("Confirmed financial allocations and their audit trail must be preserved")
