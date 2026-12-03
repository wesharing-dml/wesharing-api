"""Consent completion, report evidence, independent blocks/visibility/sanctions."""
from alembic import op

revision = "20261014180000"
down_revision = "20261008140000"
branch_labels = None
depends_on = None


DDL = [
"""CREATE TABLE user_age_confirmations (
 user_id bigint PRIMARY KEY REFERENCES users(id), confirmed boolean NOT NULL CHECK(confirmed),
 confirmed_at timestamp NOT NULL DEFAULT timezone('UTC', now()), source varchar(50) NOT NULL)""",
"""CREATE TABLE moderation_cases (
 id bigserial PRIMARY KEY, kind varchar(10) NOT NULL CHECK(kind IN ('REPORT','BLOCK')),
 reporter_user_id bigint NOT NULL REFERENCES users(id), target_user_id bigint NOT NULL REFERENCES users(id),
 target_type varchar(30) NOT NULL CHECK(target_type IN ('EVENT_REVIEW','SPACE_REVIEW','LIVE_FEEDBACK','ACTION_NOTE','PROFILE')),
 target_id bigint NOT NULL, event_id bigint, space_id bigint,
 reason text NOT NULL, snapshot jsonb NOT NULL, snapshot_hash varchar(64) NOT NULL,
 status varchar(20) NOT NULL DEFAULT 'RECEIVED' CHECK(status IN ('RECEIVED','REVIEWING','COMPLETED')),
 verdict varchar(20) CHECK(verdict IN ('NO_VIOLATION','VIOLATION')),
 internal_reason text, public_reason text, processed_by bigint,
 created_at timestamp NOT NULL DEFAULT timezone('UTC',now()), completed_at timestamp,
 purge_after timestamp, dispute_held boolean NOT NULL DEFAULT false, legal_held boolean NOT NULL DEFAULT false,
 evidence_purged_at timestamp, CHECK(reporter_user_id <> target_user_id))""",
"""CREATE UNIQUE INDEX uq_open_moderation_report ON moderation_cases(reporter_user_id,target_type,target_id)
 WHERE kind='REPORT' AND status <> 'COMPLETED'""",
"CREATE INDEX idx_moderation_cases_queue ON moderation_cases(kind,status,created_at)",
"""CREATE TABLE user_blocks (
 id bigserial PRIMARY KEY, blocker_user_id bigint NOT NULL REFERENCES users(id), blocked_user_id bigint NOT NULL REFERENCES users(id),
 case_id bigint NOT NULL UNIQUE REFERENCES moderation_cases(id), created_at timestamp NOT NULL DEFAULT timezone('UTC',now()),
 ended_at timestamp, CHECK(blocker_user_id <> blocked_user_id))""",
"CREATE UNIQUE INDEX uq_active_user_block ON user_blocks(blocker_user_id,blocked_user_id) WHERE ended_at IS NULL",
"""CREATE TABLE moderation_visibility (
 target_type varchar(30) NOT NULL, target_id bigint NOT NULL, hidden boolean NOT NULL DEFAULT false,
 case_id bigint NOT NULL REFERENCES moderation_cases(id), updated_at timestamp NOT NULL DEFAULT timezone('UTC',now()),
 PRIMARY KEY(target_type,target_id))""",
"""CREATE TABLE user_sanctions (
 id bigserial PRIMARY KEY, user_id bigint NOT NULL REFERENCES users(id), case_id bigint NOT NULL UNIQUE REFERENCES moderation_cases(id),
 sanction_type varchar(20) NOT NULL CHECK(sanction_type IN ('TEMPORARY','SUSPENDED')),
 starts_at timestamp NOT NULL DEFAULT timezone('UTC',now()), ends_at timestamp, public_reason text NOT NULL,
 applied_by bigint NOT NULL, released_at timestamp, released_by bigint, release_reason text, expiry_notified_at timestamp,
 CHECK((sanction_type='TEMPORARY' AND ends_at=starts_at+interval '120 hours') OR (sanction_type='SUSPENDED' AND ends_at IS NULL)))""",
"CREATE INDEX idx_user_sanctions_active ON user_sanctions(user_id,released_at,ends_at)",
"""CREATE TABLE moderation_audits (
 id bigserial PRIMARY KEY, case_id bigint REFERENCES moderation_cases(id), admin_id bigint, user_id bigint,
 action varchar(50) NOT NULL, reason text, details jsonb NOT NULL DEFAULT '{}'::jsonb,
 created_at timestamp NOT NULL DEFAULT timezone('UTC',now()))""",
"""CREATE TABLE moderation_evidence_assets (
 id bigserial PRIMARY KEY, case_id bigint NOT NULL REFERENCES moderation_cases(id),
 content_type varchar(100) NOT NULL, document_hash varchar(64) NOT NULL, body bytea NOT NULL,
 CHECK(octet_length(body)<=10485760))""",
"CREATE INDEX idx_moderation_evidence_case ON moderation_evidence_assets(case_id)",
"CREATE INDEX idx_moderation_retention_due ON moderation_cases(purge_after) WHERE evidence_purged_at IS NULL",
]


# DB guards cover old screens, administrator approvals and worker entry points.
DDL.extend([
"""CREATE FUNCTION policy_assert_new_transaction(p_user bigint,p_owners bigint[]) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS(SELECT 1 FROM user_sanctions WHERE user_id=p_user AND released_at IS NULL AND (ends_at IS NULL OR ends_at>timezone('UTC',now()))) THEN
   RAISE EXCEPTION 'ACCOUNT_ACTIVITY_RESTRICTED' USING ERRCODE='42501';
 END IF;
 IF EXISTS(SELECT 1 FROM user_blocks WHERE blocker_user_id=ANY(p_owners) AND blocked_user_id=p_user AND ended_at IS NULL) THEN
   RAISE EXCEPTION 'BLOCK_RELATION_RESTRICTED' USING ERRCODE='42501';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM users WHERE id=p_user AND status='ACTIVE' AND deleted_at IS NULL) THEN
   RAISE EXCEPTION 'SIGNUP_INCOMPLETE' USING ERRCODE='42501';
 END IF;
 IF EXISTS(SELECT 1 FROM terms t JOIN LATERAL (
     SELECT r.id,r.metadata_json FROM term_revisions r WHERE r.term_id=t.id
       AND coalesce(nullif(r.metadata_json->>'effective_at','')::date,date '0001-01-01') <= timezone('Asia/Seoul',now())::date
       ORDER BY r.revision_number DESC LIMIT 1
   ) r ON true WHERE t.term_key IN ('settings_service_terms_v1','settings_privacy_policy_v1') AND t.locale='ko'
     AND t.is_active AND t.deleted_at IS NULL AND NOT EXISTS(SELECT 1 FROM user_term_consents c WHERE c.user_id=p_user AND c.term_id=t.id
       AND c.withdrawn_at IS NULL AND c.deleted_at IS NULL AND (c.term_revision_id=r.id OR EXISTS(
         SELECT 1 FROM terms ct JOIN term_revisions cr ON cr.id=c.term_revision_id AND cr.term_id=ct.id
         WHERE ct.id=c.term_id AND ct.term_key=t.term_key AND ct.is_active AND ct.deleted_at IS NULL
           AND coalesce(cr.metadata_json->>'version','1.0')=coalesce(r.metadata_json->>'version','1.0')
           AND left(coalesce(cr.metadata_json->>'effective_at','0001-01-01'),10)=left(coalesce(r.metadata_json->>'effective_at','0001-01-01'),10)
           AND cr.id=(SELECT lr.id FROM term_revisions lr WHERE lr.term_id=ct.id
             AND coalesce(nullif(lr.metadata_json->>'effective_at','')::date,date '0001-01-01')<=timezone('Asia/Seoul',now())::date
             ORDER BY lr.revision_number DESC LIMIT 1))))) THEN
   RAISE EXCEPTION 'REQUIRED_TERMS_CONSENT_REQUIRED' USING ERRCODE='42501';
 END IF;
END $$
""",
"""CREATE FUNCTION policy_guard_transaction_write() RETURNS trigger LANGUAGE plpgsql AS $$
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
END $$""",
"""CREATE TRIGGER policy_guard_events BEFORE INSERT OR UPDATE ON events FOR EACH ROW EXECUTE FUNCTION policy_guard_transaction_write()""",
"""CREATE TRIGGER policy_guard_participants BEFORE INSERT OR UPDATE ON event_participants FOR EACH ROW EXECUTE FUNCTION policy_guard_transaction_write()""",
"""CREATE TRIGGER policy_guard_payments BEFORE INSERT OR UPDATE ON event_payments FOR EACH ROW EXECUTE FUNCTION policy_guard_transaction_write()"""
])

DDL.append("""CREATE OR REPLACE FUNCTION pin_term_consent_revision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE active_id bigint; managed_key text;
BEGIN
 IF TG_OP='UPDATE' THEN
  IF NEW.term_id IS DISTINCT FROM OLD.term_id OR NEW.term_revision_id IS DISTINCT FROM OLD.term_revision_id
     OR NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.term_key IS DISTINCT FROM OLD.term_key
     OR NEW.document_version IS DISTINCT FROM OLD.document_version OR NEW.document_type IS DISTINCT FROM OLD.document_type
     OR NEW.consented_at IS DISTINCT FROM OLD.consented_at OR NEW.consent_source IS DISTINCT FROM OLD.consent_source THEN
    RAISE EXCEPTION 'Consent document reference is immutable' USING ERRCODE='55000';
  END IF;
 ELSE
  SELECT term_key,current_revision_id INTO managed_key,active_id FROM terms WHERE id=NEW.term_id FOR SHARE;
  IF managed_key IN ('settings_service_terms_v1','settings_privacy_policy_v1','settings_location_terms_v1') THEN
   SELECT id INTO active_id FROM term_revisions WHERE term_id=NEW.term_id
    AND coalesce(nullif(metadata_json->>'effective_at','')::date,date '0001-01-01') <= timezone('Asia/Seoul',now())::date
    ORDER BY revision_number DESC LIMIT 1;
  END IF;
  IF active_id IS NULL THEN RAISE EXCEPTION 'Effective consent document unavailable' USING ERRCODE='40001'; END IF;
  IF NEW.term_revision_id IS NULL THEN NEW.term_revision_id=active_id; END IF;
  IF NEW.term_revision_id IS DISTINCT FROM active_id THEN
   RAISE EXCEPTION 'Consent revision is no longer effective' USING ERRCODE='40001';
  END IF;
 END IF;
 RETURN NEW;
END $$""")


# Serialize document publication with payment confirmation; retain the existing
# immutable publication function and its revision conflict checks.
DDL.append("""CREATE OR REPLACE FUNCTION publish_term_revision(p_term_id bigint,p_expected_revision_id bigint,p_title text,p_content text,
 p_metadata jsonb,p_reason text,p_actor text) RETURNS term_revisions LANGUAGE plpgsql AS $$
DECLARE t terms; r term_revisions; h text;
BEGIN
 PERFORM pg_advisory_xact_lock(20261014,1);
 SELECT * INTO t FROM terms WHERE id=p_term_id AND deleted_at IS NULL FOR UPDATE;
 IF NOT FOUND OR t.current_revision_id IS NULL THEN
  RAISE EXCEPTION 'Managed term not found' USING ERRCODE='P0002';
 END IF;
 IF trim(p_title)='' OR trim(p_content)='' OR trim(p_reason)='' OR trim(p_actor)='' THEN
  RAISE EXCEPTION 'Title, content, change reason and actor are required' USING ERRCODE='23514';
 END IF;
 h=term_document_hash(p_title,p_content,p_metadata);
 SELECT * INTO r FROM term_revisions WHERE id=t.current_revision_id;
 IF r.document_hash=h THEN RETURN r; END IF;
 IF t.current_revision_id IS DISTINCT FROM p_expected_revision_id THEN
  RAISE EXCEPTION 'Another editor published a revision; reload before saving' USING ERRCODE='40001';
 END IF;
 INSERT INTO term_revisions(term_id,revision_number,title,content,metadata_json,document_hash,change_reason,changed_by)
 VALUES(t.id,r.revision_number+1,p_title,p_content,p_metadata,h,p_reason,p_actor) RETURNING * INTO r;
 UPDATE terms SET title=p_title,content=p_content,metadata_json=p_metadata,current_revision_id=r.id,
 updated_at=(now() AT TIME ZONE 'UTC') WHERE id=t.id;
 RETURN r;
END
$$;
""")
DDL.extend([
 "CREATE TRIGGER policy_guard_bookings BEFORE INSERT OR UPDATE ON bookings FOR EACH ROW EXECUTE FUNCTION policy_guard_transaction_write()",
 "CREATE TRIGGER policy_guard_legacy_payments BEFORE INSERT OR UPDATE ON payments FOR EACH ROW EXECUTE FUNCTION policy_guard_transaction_write()",
])

def upgrade():
    for sql in DDL:
        op.execute(sql)


def downgrade():
    raise RuntimeError("Evidence, consents and moderation audit history must be preserved")
