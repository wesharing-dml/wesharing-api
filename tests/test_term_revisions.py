import asyncio
import importlib.util
import os
from pathlib import Path
import unittest

import psycopg2
from psycopg2.extras import Json
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.main
from app.routes.terms import record_term_consents, withdraw_optional_term_consent, get_consented_term_document, list_my_term_consents
from app.schemas.terms import TermConsentRequest

TEST_URL = os.environ.get("TERM_REVISION_TEST_URL", "")
LOCATION = "settings_location_terms_v1"
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(TEST_URL, "Set TERM_REVISION_TEST_URL to the dedicated local test DB")
class TermRevisionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from urllib.parse import urlsplit
        parsed = urlsplit(TEST_URL)
        self.assertIn(parsed.hostname, {"127.0.0.1", "localhost"})
        self.assertEqual(parsed.port, 15498)
        self.assertEqual(parsed.path, "/dml_terms_revision_test")
        spec = importlib.util.spec_from_file_location("term_revision_migration", ROOT / "alembic/versions/20261002140000_add_immutable_term_revisions.py")
        migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
        with psycopg2.connect(TEST_URL) as conn, conn.cursor() as c:
            c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
            c.execute("""
                CREATE TABLE users(id bigint PRIMARY KEY);
                INSERT INTO users VALUES(1),(2);
                CREATE TABLE terms(id bigserial PRIMARY KEY, term_key varchar(100),locale varchar(10),
                  term_type varchar(50),category varchar(50),title varchar(200),content text,
                  metadata_json jsonb,is_required boolean,is_active boolean,sort_order integer,
                  created_at timestamp DEFAULT now(),updated_at timestamp DEFAULT now(),deleted_at timestamp,
                  UNIQUE(term_key,locale));
                CREATE TABLE user_term_consents(id bigserial PRIMARY KEY,user_id integer REFERENCES users(id),
                  term_id integer REFERENCES terms(id) ON DELETE RESTRICT,term_key varchar(100),
                  document_type varchar(50),document_version varchar(30),consent_source varchar(50),
                  consented_at timestamp DEFAULT now(),withdrawn_at timestamp,created_at timestamp DEFAULT now(),
                  updated_at timestamp DEFAULT now(),deleted_at timestamp);
            """)
            for id_, key, category, required, order in [(114,"settings_service_terms_v1","SERVICE_TERMS",True,10),
              (115,"settings_privacy_policy_v1","PRIVACY_POLICY",True,20),
              (116,LOCATION,"LOCATION_TERMS",False,30),(4,"pricing_deposit_refund_policy","PRICING_INFO",False,40)]:
                c.execute("INSERT INTO terms(id,term_key,locale,term_type,category,title,content,metadata_json,is_required,is_active,sort_order) VALUES(%s,%s,'ko','CONTRACT_STANDARD',%s,%s,%s,%s,%s,true,%s)",
                          (id_,key,category,"기존 약관","<p>기존 원문</p>",Json({"version":"1.0","effective_at":"2026-10-01","announced_at":"2026-09-16"}),required,order))
            c.execute("INSERT INTO user_term_consents(user_id,term_id,term_key,document_type,document_version,consent_source) VALUES(1,116,%s,'LOCATION_TERMS','1.0','settings')",(LOCATION,))
            c.execute(migration.SCHEMA_SQL)
            c.execute("SELECT current_revision_id FROM terms WHERE id=116");self.baseline=c.fetchone()[0]
        self.engine=create_async_engine(TEST_URL.replace("postgresql://","postgresql+asyncpg://"))
        self.sessions=async_sessionmaker(self.engine,expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def publish(self, expected=None, content="<p>새 원문</p>"):
        async with self.sessions() as db:
            result=await db.execute(text("SELECT * FROM publish_term_revision(116,:expected,'기존 약관',:content,'{\"version\":\"1.0\",\"effective_at\":\"2026-10-01\",\"announced_at\":\"2026-09-16\"}'::jsonb,'변경 이유','test:editor')"),{"expected":expected or self.baseline,"content":content})
            revision=dict(result.mappings().one());await db.commit();return revision

    async def test_baseline_pins_existing_consent_and_new_text_is_separate(self):
        new=await self.publish()
        async with self.sessions() as db:
            document=await get_consented_term_document(consent_id=1,user_data={"user_id":1},db=db)
            self.assertEqual(document["content"],"<p>기존 원문</p>")
            self.assertEqual(document["revision_id"],self.baseline)
            self.assertNotEqual(new["id"],self.baseline)
            history = await list_my_term_consents(user_data={"user_id":1},db=db)
            self.assertFalse(history.items[0].is_current_revision)
            current=(await db.execute(text("SELECT current_revision_id,content FROM terms WHERE id=116"))).one()
            self.assertEqual(current,(new["id"],"<p>새 원문</p>"))

    async def test_duplicate_publish_is_idempotent_even_on_request_retry(self):
        first=await self.publish();retry=await self.publish()
        self.assertEqual(first["id"],retry["id"])
        async with self.sessions() as db:
            self.assertEqual((await db.execute(text("SELECT count(*) FROM term_revisions WHERE term_id=116"))).scalar_one(),2)

    async def test_conflicting_edit_is_rejected_without_overwriting(self):
        first=await self.publish()
        with self.assertRaises(Exception) as error:
            await self.publish(content="<p>다른 관리자 편집</p>")
        self.assertIn("Another editor",str(error.exception))
        async with self.sessions() as db:
            self.assertEqual((await db.execute(text("SELECT current_revision_id FROM terms WHERE id=116"))).scalar_one(),first["id"])

    async def test_revision_update_delete_and_unversioned_edit_are_blocked(self):
        for statement in ["UPDATE term_revisions SET content='bad' WHERE term_id=116", "DELETE FROM term_revisions WHERE term_id=116", "UPDATE terms SET content='bad' WHERE id=116"]:
            with psycopg2.connect(TEST_URL) as conn:
                with self.assertRaises(psycopg2.Error):
                    with conn.cursor() as c:c.execute(statement)
                conn.rollback()

    async def test_new_consent_has_new_revision_and_old_key_withdraws_all(self):
        new=await self.publish()
        request=TermConsentRequest(term_keys=[LOCATION],expected_revision_ids={LOCATION:new["id"]})
        async with self.sessions() as db:
            response=await record_term_consents(request=request,user_data={"user_id":1},db=db)
            self.assertEqual({r.revision_id for r in response.items},{self.baseline,new["id"]})
            await record_term_consents(request=request,user_data={"user_id":1},db=db)
            self.assertEqual((await db.execute(text("SELECT count(*) FROM user_term_consents"))).scalar_one(),2)
            await withdraw_optional_term_consent(term_key=LOCATION,user_data={"user_id":1},db=db)
            self.assertEqual((await db.execute(text("SELECT count(*) FROM user_term_consents WHERE withdrawn_at IS NULL"))).scalar_one(),0)
            self.assertEqual((await db.execute(text("SELECT count(*) FROM user_term_consents"))).scalar_one(),2)

    async def test_stale_screen_consent_is_rejected(self):
        await self.publish()
        async with self.sessions() as db:
            with self.assertRaises(HTTPException) as error:
                await record_term_consents(request=TermConsentRequest(term_keys=[LOCATION],expected_revision_ids={LOCATION:self.baseline}),user_data={"user_id":1},db=db)
            self.assertEqual(error.exception.status_code,409)

    async def test_other_users_consent_document_is_private(self):
        async with self.sessions() as db:
            with self.assertRaises(HTTPException) as error:
                await get_consented_term_document(consent_id=1,user_data={"user_id":2},db=db)
            self.assertEqual(error.exception.status_code,404)

    async def test_parallel_edit_only_one_different_revision_wins(self):
        results=await asyncio.gather(self.publish(content="<p>편집 A</p>"),self.publish(content="<p>편집 B</p>"),return_exceptions=True)
        self.assertEqual(sum(isinstance(r,dict) for r in results),1)
        self.assertEqual(sum(isinstance(r,Exception) for r in results),1)


if __name__=="__main__":unittest.main()
