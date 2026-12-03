import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.main  # Register all ORM models, as on API startup.
from app.models.terms import Term
from app.models.term_revisions import TermRevision
from app.routes.terms import list_settings_terms, record_term_consents, withdraw_optional_term_consent
from app.schemas.terms import TermConsentRequest


SERVICE = "settings_service_terms_v1"
PRIVACY = "settings_privacy_policy_v1"
LOCATION = "settings_location_terms_v1"
REFUND = "pricing_deposit_refund_policy"


class SettingsTermsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        # Exercise the real ORM queries without connecting to any remote DB.
        # The JSONB column's JSON processor works with SQLite's text storage.
        with self.engine.begin() as connection:
            connection.exec_driver_sql("""
                CREATE TABLE terms (
                    id INTEGER PRIMARY KEY, created_at DATETIME, updated_at DATETIME,
                    deleted_at DATETIME, current_revision_id INTEGER, term_key TEXT, locale TEXT, term_type TEXT,
                    category TEXT, title TEXT, content TEXT, is_required BOOLEAN,
                    is_active BOOLEAN, sort_order INTEGER, metadata_json TEXT
                )
            """)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE term_revisions (id INTEGER PRIMARY KEY,term_id INTEGER,revision_number INTEGER,title TEXT,content TEXT,metadata_json TEXT,document_hash TEXT,change_reason TEXT,changed_by TEXT,created_at DATETIME)")
        self.session = Session(self.engine)
        self.db = AsyncMock()
        self.db.execute.side_effect = self.session.execute
        # Deliberately insert out of display order.
        for key, order in [(REFUND, 40), (LOCATION, 30), (SERVICE, 10), (PRIVACY, 20)]:
            self.add_term(key, order)
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def add_term(self, key, order, locale="ko", **overrides):
        values = dict(
            term_key=key, locale=locale,
            term_type="EVENT_PAYMENT" if key == REFUND else "CONTRACT_STANDARD",
            category="PRICING_INFO" if key == REFUND else "TEST",
            title="위쉐어링 취소 및 환불 정책" if key == REFUND else key,
            content="<h3>제2조 기본 환불 기준</h3><table><tbody><tr><td>100% 환불</td></tr></tbody></table>",
            is_required=key in (SERVICE, PRIVACY), is_active=True, sort_order=order,
            metadata_json={"document_type": "CANCELLATION_REFUND_POLICY", "effective_at": "2026-10-01"},
        )
        values.update(overrides)
        term = Term(**values)
        self.session.add(term)
        self.session.flush()
        revision = TermRevision(term_id=term.id,revision_number=1,title=term.title,content=term.content,metadata_json=term.metadata_json,document_hash="a"*64,change_reason="test",changed_by="test",created_at=datetime.utcnow())
        self.session.add(revision);self.session.flush();term.current_revision_id=revision.id
        return term

    async def test_settings_returns_four_in_order_with_refund_html(self):
        result = await list_settings_terms(locale="ko", db=self.db)
        self.assertEqual([item.term_key for item in result.items], [SERVICE, PRIVACY, LOCATION, REFUND])
        refund = result.items[-1]
        self.assertEqual(refund.title, "위쉐어링 취소 및 환불 정책")
        self.assertIn("<table>", refund.content)
        self.assertFalse(refund.is_required)
        self.assertEqual(refund.metadata["effective_at"], "2026-10-01")

    async def test_settings_excludes_inactive_deleted_and_unrelated_terms(self):
        self.session.query(Term).filter_by(term_key=REFUND).one().is_active = False
        self.session.query(Term).filter_by(term_key=LOCATION).one().deleted_at = datetime(2026, 10, 2)
        self.add_term("other_policy", 1)
        self.session.commit()
        result = await list_settings_terms(locale="ko", db=self.db)
        self.assertEqual([item.term_key for item in result.items], [SERVICE, PRIVACY])

    async def test_english_falls_back_to_korean_refund(self):
        self.add_term(SERVICE, 10, locale="en", content="English service terms")
        self.session.commit()
        result = await list_settings_terms(locale="en", db=self.db)
        self.assertEqual(len(result.items), 4)
        items = {item.term_key: item for item in result.items}
        self.assertEqual(items[SERVICE].locale, "en")
        self.assertEqual(items[REFUND].locale, "ko")

    async def test_english_refund_is_not_duplicated_by_fallback(self):
        self.add_term(REFUND, 40, locale="en", content="English refund policy")
        self.session.commit()
        result = await list_settings_terms(locale="en", db=self.db)
        refunds = [item for item in result.items if item.term_key == REFUND]
        self.assertEqual(len(refunds), 1)
        self.assertEqual(refunds[0].content, "English refund policy")

    async def test_refund_remains_outside_settings_consent_scope(self):
        request = TermConsentRequest(term_keys=[REFUND])
        with self.assertRaises(HTTPException) as error:
            await record_term_consents(request=request, user_data={"user_id": 1}, db=self.db)
        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(error.exception.detail["code"], "INVALID_SETTINGS_TERM_KEYS")
        self.db.execute.assert_not_awaited()
        self.db.commit.assert_not_awaited()

    async def test_existing_location_consent_can_still_be_withdrawn(self):
        term = SimpleNamespace(id=116, is_required=False)
        consent = SimpleNamespace(
            term_key=LOCATION, document_type="LOCATION_TERMS", document_version="1.0",
            consent_source="settings", consented_at=datetime(2026, 10, 1), withdrawn_at=None,
        )
        db = AsyncMock()
        db.execute.side_effect = [
            Mock(scalar_one_or_none=Mock(return_value=term)),
            Mock(),
            Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=[consent])))),
        ]
        result = await withdraw_optional_term_consent(term_key=LOCATION, user_data={"user_id": 1}, db=db)
        self.assertEqual(result.term_key, LOCATION)
        self.assertIsNotNone(result.withdrawn_at)
        db.commit.assert_awaited_once()

    async def test_future_privacy_and_refund_keep_effective_revision_in_both_endpoints(self):
        from app.routes.terms import list_terms
        for key in [PRIVACY, REFUND]:
            term=self.session.query(Term).filter_by(term_key=key).one()
            new=TermRevision(term_id=term.id,revision_number=2,title="시행 예정",content="FUTURE BODY",
                metadata_json={"version":"2.0","effective_at":"2099-01-01"},document_hash="b"*64,change_reason="test",changed_by="test",created_at=datetime.utcnow())
            self.session.add(new);self.session.flush();term.current_revision_id=new.id;term.content=new.content;term.metadata_json=new.metadata_json
        self.session.commit()
        settings=await list_settings_terms(locale="ko",db=self.db)
        self.assertEqual(len(settings.upcoming),2)
        for item in settings.items:
            self.assertNotEqual(item.content,"FUTURE BODY")
        generic=await list_terms(term_type=None,term_key=REFUND,is_active=None,category=None,locale="ko",db=self.db)
        self.assertNotEqual(generic.items[0].content,"FUTURE BODY")
        self.assertFalse(generic.items[0].is_required)

    async def test_stale_refund_translation_falls_back_to_effective_korean(self):
        self.add_term(REFUND,40,locale="en",content="STALE TRANSLATION",metadata_json={"status":"TODO"})
        self.session.commit()
        result=await list_settings_terms(locale="en",db=self.db)
        refund=next(item for item in result.items if item.term_key==REFUND)
        self.assertEqual(refund.locale,"ko")
        self.assertNotEqual(refund.content,"STALE TRANSLATION")

    async def test_required_location_uses_canonical_row_without_adding_refund_consent(self):
        term=self.session.query(Term).filter_by(term_key=LOCATION).one();term.is_required=True;self.session.commit()
        result=await list_settings_terms(locale="ko",db=self.db)
        self.assertEqual([item.term_key for item in result.items if item.is_required],[SERVICE,PRIVACY,LOCATION])

    def test_effective_revision_respects_kst_midnight_and_timezone_aware_values(self):
        from datetime import timezone,timedelta
        from app.services.consent_policy_service import effective_revision
        revisions=[SimpleNamespace(revision_number=1,metadata_json={"effective_at":"2026-11-30"}),
                   SimpleNamespace(revision_number=2,metadata_json={"effective_at":"2026-12-01"})]
        self.assertEqual(effective_revision(revisions,datetime(2026,11,30,14,59)).revision_number,1)
        self.assertEqual(effective_revision(revisions,datetime(2026,11,30,15,tzinfo=timezone.utc)).revision_number,2)
        self.assertEqual(effective_revision(revisions,datetime(2026,11,30,20,tzinfo=timezone(timedelta(hours=9)))).revision_number,1)

    async def test_http_settings_and_status_use_canonical_documents_without_cache_or_consent_writes(self):
        import httpx
        from fastapi import FastAPI
        from app.routes.terms import router,get_async_db,get_user_from_token
        from app.models.users import User
        from app.models.user_term_consents import UserTermConsent
        location=self.session.query(Term).filter_by(term_key=LOCATION).one();location.is_required=True;self.session.commit()
        existing=[SimpleNamespace(term_id=term.id,term_revision_id=term.current_revision_id) for term in self.session.query(Term).filter(Term.term_key.in_([SERVICE,PRIVACY])).all()]
        user=SimpleNamespace(real_name="테스트",phone_number="01000000000",email="test@example.invalid",contact_email=None,nickname="테스트",status="ACTIVE")
        def execute(statement,*args,**kwargs):
            descriptions=getattr(statement,'column_descriptions',[])
            entity=descriptions[0].get('entity') if descriptions else None
            if entity is User:return Mock(scalar_one_or_none=Mock(return_value=user))
            if entity is UserTermConsent:return Mock(scalars=Mock(return_value=existing))
            if 'user_age_confirmations' in str(statement):return Mock(scalar=Mock(return_value=datetime(2026,1,1)))
            return self.session.execute(statement,*args,**kwargs)
        self.db.execute.side_effect=execute
        app=FastAPI();app.include_router(router,prefix='/api')
        async def db():yield self.db
        async def auth():return {'user_id':1}
        app.dependency_overrides[get_async_db]=db;app.dependency_overrides[get_user_from_token]=auth
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://test') as client:
            settings=await client.get('/api/terms/settings?locale=ko');status=await client.get('/api/terms/me/status')
        self.assertEqual(settings.status_code,200,settings.text);self.assertEqual(status.status_code,200,status.text)
        self.assertEqual(settings.headers['cache-control'],'no-store');self.assertEqual(status.headers['cache-control'],'no-store')
        self.assertEqual(status.json()['missing_term_keys'],[LOCATION])
        self.assertNotIn(REFUND,[item['term_key'] for item in status.json()['required_documents']])
        shown={item['term_key']:item for item in settings.json()['items']}
        for item in status.json()['required_documents']:
            self.assertEqual((item['revision_id'],item['content']),(shown[item['term_key']]['revision_id'],shown[item['term_key']]['content']))
        self.db.add.assert_not_called();self.db.commit.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
