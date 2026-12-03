"""Allow a provider to request rework on a proposal submitted under earlier terms."""
from alembic import op

revision = "20261112120000"
down_revision = "20261025100000"
branch_labels = None
depends_on = None

_HAS_TERMS_ON = """
CREATE OR REPLACE FUNCTION policy_has_terms_on(p_user bigint,p_terms_on date) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT NOT EXISTS(SELECT 1 FROM terms t JOIN LATERAL (
     SELECT r.id,r.metadata_json FROM term_revisions r WHERE r.term_id=t.id
       AND coalesce(nullif(r.metadata_json->>'effective_at','')::date,date '0001-01-01') <= p_terms_on
       ORDER BY r.revision_number DESC LIMIT 1
   ) r ON true WHERE t.term_key IN ('settings_service_terms_v1','settings_privacy_policy_v1') AND t.locale='ko'
     AND t.is_active AND t.deleted_at IS NULL AND NOT EXISTS(SELECT 1 FROM user_term_consents c WHERE c.user_id=p_user AND c.term_id=t.id
       AND c.withdrawn_at IS NULL AND c.deleted_at IS NULL AND (c.term_revision_id=r.id OR EXISTS(
         SELECT 1 FROM terms ct JOIN term_revisions cr ON cr.id=c.term_revision_id AND cr.term_id=ct.id
         WHERE ct.id=c.term_id AND ct.term_key=t.term_key AND ct.is_active AND ct.deleted_at IS NULL
           AND coalesce(cr.metadata_json->>'version','1.0')=coalesce(r.metadata_json->>'version','1.0')
           AND left(coalesce(cr.metadata_json->>'effective_at','0001-01-01'),10)=left(coalesce(r.metadata_json->>'effective_at','0001-01-01'),10)
           AND cr.id=(SELECT lr.id FROM term_revisions lr WHERE lr.term_id=ct.id
             AND coalesce(nullif(lr.metadata_json->>'effective_at','')::date,date '0001-01-01')<=p_terms_on
             ORDER BY lr.revision_number DESC LIMIT 1)))));
$$
"""

_TRANSACTION_GUARD = """
CREATE OR REPLACE FUNCTION policy_guard_transaction_write() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE owner_user bigint; proposer bigint; lifecycle text; subject bigint; owners bigint[];
BEGIN
 PERFORM pg_advisory_xact_lock(20261014,1);
 IF TG_TABLE_NAME='events' THEN
   IF TG_OP='UPDATE' AND OLD.proposal_check_result->>'application_end_reason'='POLICY_RESTRICTED'
      AND NEW.lifecycle_status NOT IN ('CANCELLED','REJECTED','FAILED','EXPIRED_UNPAID') THEN
      RAISE EXCEPTION 'APPLICATION_TERMINATED' USING ERRCODE='42501';
   END IF;
   IF TG_OP='UPDATE' AND (OLD.lifecycle_status IN ('PAYMENT_COMPLETED','EVENT_IN_PROGRESS','EVENT_COMPLETED')
       OR (NEW.lifecycle_status=OLD.lifecycle_status AND NEW.space_id=OLD.space_id)
       OR NEW.lifecycle_status IN ('CANCELLED','REJECTED','FAILED','EXPIRED_UNPAID')) THEN RETURN NEW; END IF;
   subject:=NEW.proposer_id;
   SELECT CASE WHEN owner_id ~ '^u_[0-9]+$' THEN substring(owner_id FROM 3)::bigint END INTO owner_user FROM spaces WHERE id=NEW.space_id;
   owners:=ARRAY[owner_user];
 ELSIF TG_TABLE_NAME='event_participants' THEN
   IF NEW.application_status IN ('CANCELLED','REJECTED') THEN RETURN NEW; END IF;
   IF TG_OP='UPDATE' AND NEW.application_status=OLD.application_status THEN RETURN NEW; END IF;
   subject:=NEW.user_id;
   SELECT e.proposer_id,e.lifecycle_status,CASE WHEN s.owner_id ~ '^u_[0-9]+$' THEN substring(s.owner_id FROM 3)::bigint END
       INTO proposer,lifecycle,owner_user FROM events e JOIN spaces s ON s.id=e.space_id WHERE e.id=NEW.event_id;
   IF lifecycle IN ('CANCELLED','REJECTED','FAILED','EXPIRED_UNPAID') THEN
       RAISE EXCEPTION 'APPLICATION_TERMINATED' USING ERRCODE='42501'; END IF;
   owners:=ARRAY[proposer,owner_user];
 ELSIF TG_TABLE_NAME='bookings' THEN
   IF TG_OP='UPDATE' AND OLD.additional_info->>'application_end_reason'='POLICY_RESTRICTED'
       AND NEW.status NOT IN ('CANCELLED','REJECTED','FAILED') THEN
       RAISE EXCEPTION 'APPLICATION_TERMINATED' USING ERRCODE='42501'; END IF;
   IF NEW.status IN ('CANCELLED','REJECTED','FAILED') OR (TG_OP='UPDATE' AND
       (OLD.status IN ('CONFIRMED','COMPLETED','IN_PROGRESS') OR NEW.status=OLD.status)) THEN RETURN NEW; END IF;
   subject:=NEW.user_id;
   SELECT CASE WHEN owner_id ~ '^u_[0-9]+$' THEN substring(owner_id FROM 3)::bigint END INTO owner_user FROM spaces WHERE id=NEW.space_id;
   owners:=ARRAY[owner_user];
 ELSIF TG_TABLE_NAME='payments' THEN
   IF NEW.payment_status<>'COMPLETED' OR (TG_OP='UPDATE' AND OLD.payment_status='COMPLETED') THEN RETURN NEW; END IF;
   SELECT b.user_id,b.status,CASE WHEN s.owner_id ~ '^u_[0-9]+$' THEN substring(s.owner_id FROM 3)::bigint END
       INTO subject,lifecycle,owner_user FROM bookings b JOIN spaces s ON s.id=b.space_id WHERE b.id=NEW.booking_id;
   IF lifecycle IN ('CANCELLED','REJECTED','FAILED') THEN RAISE EXCEPTION 'APPLICATION_TERMINATED' USING ERRCODE='42501'; END IF;
   owners:=ARRAY[owner_user];
 ELSIF TG_TABLE_NAME='event_payments' THEN
   IF NEW.status<>'COMPLETED' OR (TG_OP='UPDATE' AND OLD.status='COMPLETED') THEN RETURN NEW; END IF;
   subject:=NEW.user_id;
   SELECT e.proposer_id,e.lifecycle_status,CASE WHEN s.owner_id ~ '^u_[0-9]+$' THEN substring(s.owner_id FROM 3)::bigint END
       INTO proposer,lifecycle,owner_user FROM events e JOIN spaces s ON s.id=e.space_id WHERE e.id=NEW.event_id;
   IF lifecycle IN ('CANCELLED','REJECTED','FAILED','EXPIRED_UNPAID') THEN
       RAISE EXCEPTION 'APPLICATION_TERMINATED' USING ERRCODE='42501'; END IF;
   owners:=ARRAY[proposer,owner_user];
 END IF;
 IF (TG_TABLE_NAME IN ('events','bookings','payments') OR lifecycle NOT IN ('PAYMENT_COMPLETED','EVENT_IN_PROGRESS','EVENT_COMPLETED'))
    AND EXISTS(SELECT 1 FROM user_sanctions WHERE user_id=ANY(owners) AND user_id<>subject
       AND released_at IS NULL AND (ends_at IS NULL OR ends_at>timezone('UTC',now()))) THEN
    RAISE EXCEPTION 'TRANSACTION_COUNTERPARTY_RESTRICTED' USING ERRCODE='42501';
 END IF;
 PERFORM policy_assert_new_transaction(subject,owners);
 RETURN NEW;
END $$
"""

_ASSERT_CURRENT_TERMS = " PERFORM policy_assert_new_transaction(subject,owners);"
_REWORK_CONSENT_FALLBACK = """
 IF TG_TABLE_NAME='events' AND TG_OP='UPDATE' THEN
   IF OLD.lifecycle_status='DELIBERATION_IN_PROGRESS' AND NEW.lifecycle_status='LIGHT_DELIBERATION_REQUIRED' THEN
     BEGIN
       PERFORM policy_assert_new_transaction(subject,owners);
     EXCEPTION WHEN insufficient_privilege THEN
       IF SQLERRM <> 'REQUIRED_TERMS_CONSENT_REQUIRED'
          OR OLD.status NOT IN ('light_deliberation_required','deliberation_requested')
          OR NEW.status <> 'light_deliberation_required'
          OR OLD.proposal_check_status IS DISTINCT FROM 'LIGHT_DELIBERATION'
          OR OLD.deleted_at IS NOT NULL
          OR (to_jsonb(NEW) - ARRAY['status','lifecycle_status','updated_at']) IS DISTINCT FROM
             (to_jsonb(OLD) - ARRAY['status','lifecycle_status','updated_at'])
          OR NOT EXISTS (
             SELECT 1 FROM event_deliberations d
             WHERE d.event_id=OLD.id AND d.space_id=OLD.space_id AND d.proposer_id=OLD.proposer_id
               AND d.deleted_at IS NULL AND d.status='REWORK_REQUIRED'
               AND d.approval_context #>> '{light_adjustment,owner_review,decision}' = 'rework_required'
               AND d.approval_context #>> '{light_adjustment,owner_review,reviewed_by}' = owner_user::text
               AND jsonb_typeof(d.approval_context #> '{light_adjustment,proposer_submission}') = 'object'
          ) THEN
         RAISE;
       END IF;
       -- Events are created by the original submission; timestamps are stored as UTC.
       IF NOT policy_has_terms_on(subject,((OLD.created_at AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Seoul')::date) THEN
         RAISE;
       END IF;
     END;
     RETURN NEW;
   END IF;
 END IF;
 PERFORM policy_assert_new_transaction(subject,owners);
"""


def upgrade():
    op.execute(_HAS_TERMS_ON)
    op.execute(_TRANSACTION_GUARD.replace(_ASSERT_CURRENT_TERMS, _REWORK_CONSENT_FALLBACK))


def downgrade():
    op.execute(_TRANSACTION_GUARD)
    op.execute("DROP FUNCTION policy_has_terms_on(bigint,date)")
