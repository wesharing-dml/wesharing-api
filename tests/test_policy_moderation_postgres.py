"""Run only against the disposable local Postgres container (never DEV/STAGE).
DML_POLICY_TEST_POSTGRES=1 DB_HOST=127.0.0.1 DB_PORT=55432 ... python -m unittest tests.test_policy_moderation_postgres
"""
import asyncio
import os
import unittest
from datetime import datetime,timedelta
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException, BackgroundTasks
from sqlalchemy import select,text,func
from sqlalchemy.ext.asyncio import AsyncSession,create_async_engine
import app.main
from app.models.users import User
from app.models.spaces import Space
from app.models.events import Event
from app.models.event_reviews import EventReview
from app.models.event_participants import EventParticipant
from app.models.event_payments import EventPayment
from app.models.terms import Term
from app.models.term_revisions import TermRevision
from app.models.user_term_consents import UserTermConsent
from app.schemas.users import UserStatus,UserProfileUpdateRequest
from app.schemas.terms import TermConsentRequest
from app.schemas.moderation import BlockUserRequest
from app.routes.terms import record_term_consents
from app.routes.users import update_my_profile
from app.routes.moderation import block_user,unblock_user
from app.services.consent_policy_service import consent_status,effective_revision,assert_signup_consents
from app.services.moderation_core import rows,review_case,set_visibility,active_sanctions,maintain_moderation,assert_transaction_allowed,policy_lock
from app.services.moderation_service import create_case
from app.services.moderation_visibility_service import prepare_read_policy,read_policy

@unittest.skipUnless(os.getenv('DML_POLICY_TEST_POSTGRES')=='1','Requires disposable local PostgreSQL')
class PolicyPostgresTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.engine=create_async_engine('postgresql+asyncpg://postgres:local-policy-test@127.0.0.1:55432/postgres')
  self.connection=await self.engine.connect();self.transaction=await self.connection.begin()
  self.db=AsyncSession(bind=self.connection,expire_on_commit=False,join_transaction_mode='create_savepoint')
  self.token=read_policy.set(None)
  self.users=[User(nickname=f'policy-test-{i}',status=UserStatus.ACTIVE,email=f'policy-{i}@example.invalid') for i in range(3)]
  self.db.add_all(self.users);await self.db.flush();self.owner,self.host,self.participant=self.users
  self.terms=[]
  for key,kind in [('settings_service_terms_v1','SERVICE_TERMS'),('settings_privacy_policy_v1','PRIVACY_POLICY')]:
   term=Term(term_key=key,locale='ko',term_type='CONTRACT_STANDARD',category=kind,title=kind,content='v1.0 original',metadata_json={'version':'1.0','effective_at':'2026-10-01'},is_required=True,is_active=True,sort_order=len(self.terms))
   self.db.add(term);await self.db.flush()
   rev=TermRevision(term_id=term.id,revision_number=1,title=kind,content='v1.0 original',metadata_json={'version':'1.0','effective_at':'2026-10-01'},document_hash='a'*64,change_reason='test fixture',changed_by='test',created_at=datetime.utcnow())
   self.db.add(rev);await self.db.flush();term.current_revision_id=rev.id
   for u in self.users:self.db.add(UserTermConsent(user_id=u.id,term_id=term.id,term_revision_id=rev.id,term_key=key,document_type=kind,document_version='1.0'))
   self.terms.append(term)
  self.space=Space(space_id='policy-test-space',name='policy test',space_type='실내',address='test',owner_id=f'u_{self.owner.id}',status='completed',amenities={},accessibility={},sensors={},rating=0)
  self.db.add(self.space);await self.db.flush()
  self.event=Event(space_id=self.space.id,proposer_id=self.host.id,activity_date='2026-12-01',start_time='10:00',end_time='12:00',title='policy test',expected_participants=10,status='risk_completed',lifecycle_status='PAYMENT_COMPLETED')
  self.db.add(self.event);await self.db.flush()
  self.review=EventReview(event_id=self.event.id,user_id=self.participant.id,overall_experience_rating=4,space_suitability='good_fit',one_line_comment='immutable original')
  self.db.add(self.review);await self.db.flush()
 async def asyncTearDown(self):
  read_policy.reset(self.token)
  await self.db.close();await self.transaction.rollback();await self.connection.close();await self.engine.dispose()
 async def report(self):return await create_case(self.db,'REPORT',self.owner.id,'EVENT_REVIEW',self.review.id,'검토 요청')
 def decision(self,**extra):return {'status':'COMPLETED','verdict':'VIOLATION','visibility':'KEEP','sanction':'NONE','internal_reason':'내부 검토 근거','public_reason':None,**extra}

 async def test_future_revision_and_consent_recheck(self):
  term=self.terms[0]
  rev=TermRevision(term_id=term.id,revision_number=2,title='v1.1',content='future original',metadata_json={'version':'1.1','effective_at':'2099-01-01'},document_hash='b'*64,change_reason='test',changed_by='test',created_at=datetime.utcnow())
  self.db.add(rev);await self.db.flush();term.title=rev.title;term.content=rev.content;term.metadata_json=rev.metadata_json;term.current_revision_id=rev.id;await self.db.flush()
  s=await consent_status(self.db,self.host.id);self.assertFalse(s['required_consent_missing']);self.assertEqual(s['required_documents'][0]['version'],'1.0');self.assertEqual(len(s['upcoming']),1)
  with self.assertRaises(HTTPException):await record_term_consents(TermConsentRequest(term_keys=[term.term_key],expected_revision_ids={term.term_key:rev.id}),{'user_id':self.host.id},self.db)
  self.assertEqual(effective_revision([SimpleNamespace(revision_number=1,metadata_json={'effective_at':'2026-10-01'}),rev],datetime(2100,1,1)).revision_number,2)

 async def test_new_signup_requires_both_consents_and_age(self):
  u=User(nickname='signup test',status=UserStatus.USER_INFO_PENDING);self.db.add(u);await self.db.flush()
  with self.assertRaises(HTTPException):await assert_signup_consents(self.db,u.id,True)
  self.assertEqual(u.status,UserStatus.USER_INFO_PENDING)
  await record_term_consents(TermConsentRequest(term_keys=[t.term_key for t in self.terms],expected_revision_ids={t.term_key:t.current_revision_id for t in self.terms}),{'user_id':u.id},self.db)
  with self.assertRaises(HTTPException):await assert_signup_consents(self.db,u.id,False)
  await assert_signup_consents(self.db,u.id,True)
  self.assertIsNotNone((await consent_status(self.db,u.id))['age_over_14_confirmed_at'])

 async def test_profile_draft_does_not_activate_signup(self):
  u=User(status=UserStatus.USER_INFO_PENDING,email='pending@example.invalid');self.db.add(u);await self.db.flush()
  async def local_db():yield self.db
  with patch('app.routes.users.get_async_db',local_db):
   result=await update_my_profile(UserProfileUpdateRequest(nickname='draft'),BackgroundTasks(),{'user_id':u.id},self.db)
   self.assertEqual(result.status,UserStatus.USER_INFO_PENDING)
   with self.assertRaises(HTTPException):await update_my_profile(UserProfileUpdateRequest(complete_signup=True,age_over_14_confirmed=True),BackgroundTasks(),{'user_id':u.id},self.db)

 async def test_only_open_reports_duplicate_and_snapshot_survives_delete(self):
  case=await self.report()
  with self.assertRaises(HTTPException):await self.report()
  self.review.one_line_comment='changed original';self.review.deleted_at=datetime.utcnow();await self.db.flush()
  stored=(await rows(self.db,'SELECT snapshot FROM moderation_cases WHERE id=:id',{'id':case['id']}))[0]
  self.assertEqual(stored['snapshot']['content']['one_line_comment'],'immutable original')
  await review_case(self.db,case['id'],1,self.decision(verdict='NO_VIOLATION'))
  self.review.deleted_at=None;await self.db.flush()
  self.assertNotEqual((await self.report())['id'],case['id'])

 async def test_visibility_admin_only_changes_on_final_or_explicit_action(self):
  case=await self.report()
  await review_case(self.db,case['id'],1,self.decision(status='REVIEWING',visibility='HIDE',public_reason='공개 안내'))
  self.assertFalse(await rows(self.db,'SELECT * FROM moderation_visibility'))
  await set_visibility(self.db,case,True,1,'긴급 사유','URGENT_HIDE')
  await review_case(self.db,case['id'],1,self.decision(verdict='NO_VIOLATION'))
  self.assertTrue((await rows(self.db,'SELECT hidden FROM moderation_visibility'))[0]['hidden'])
  await set_visibility(self.db,case,False,1,'복원 사유','UNHIDE')
  self.assertFalse((await rows(self.db,'SELECT hidden FROM moderation_visibility'))[0]['hidden'])

 async def test_personal_block_preserves_global_count_but_hides_content(self):
  await block_user(BlockUserRequest(target_user_id=self.participant.id,reason='개인 차단'),{'user_id':self.owner.id},self.db)
  await prepare_read_policy(self.db,self.owner.id)
  visible=list((await self.db.execute(select(EventReview))).scalars());self.assertEqual(visible,[])
  self.assertEqual((await self.db.execute(select(func.count(EventReview.id)))).scalar(),1)
  self.assertEqual((await self.db.execute(select(func.avg(EventReview.overall_experience_rating)))).scalar(),4)
  read_policy.set(None)
  case=await create_case(self.db,'REPORT',self.host.id,'EVENT_REVIEW',self.review.id,'공개 검토')
  await set_visibility(self.db,case,True,1,'위반 확인','HIDE');await prepare_read_policy(self.db,None)
  self.assertEqual((await self.db.execute(select(func.count(EventReview.id)))).scalar(),0)
  read_policy.set(None);await set_visibility(self.db,case,False,1,'복원','UNHIDE');await prepare_read_policy(self.db,None)
  self.assertEqual((await self.db.execute(select(func.count(EventReview.id)))).scalar(),1)

 async def test_owner_block_only_ends_pending_booking_and_dependents(self):
  pending=Event(space_id=self.space.id,proposer_id=self.host.id,activity_date='2026-12-02',title='pending',expected_participants=10,lifecycle_status='PAYMENT_PENDING')
  self.db.add(pending);await self.db.flush()
  pending_p=EventParticipant(event_id=pending.id,user_id=self.participant.id);confirmed_p=EventParticipant(event_id=self.event.id,user_id=self.participant.id)
  self.db.add_all([pending_p,confirmed_p]);await self.db.flush()
  result=await block_user(BlockUserRequest(target_user_id=self.host.id,reason='공간 제공자 차단'),{'user_id':self.owner.id},self.db)
  self.assertEqual(result['ended_events'],[pending.id]);self.assertEqual(result['ended_participants'],[pending_p.id])
  await self.db.refresh(self.event);await self.db.refresh(confirmed_p)
  self.assertEqual(self.event.lifecycle_status,'PAYMENT_COMPLETED');self.assertEqual(confirmed_p.application_status,'APPLIED')
  await unblock_user(self.host.id,{'user_id':self.owner.id},self.db)
  with self.assertRaises(HTTPException):await assert_transaction_allowed(self.db,pending.id,self.host.id)

 async def test_sanction_idempotence_120_hours_and_expiration(self):
  case=await self.report();decision=self.decision(sanction='TEMPORARY',public_reason='이용 제한 안내')
  await review_case(self.db,case['id'],1,decision);before=(await active_sanctions(self.db,self.participant.id))[0]
  await review_case(self.db,case['id'],1,decision);after=(await active_sanctions(self.db,self.participant.id))[0]
  self.assertEqual(before['starts_at'],after['starts_at']);self.assertEqual(after['ends_at']-after['starts_at'],timedelta(hours=120))
  self.assertEqual(len(await rows(self.db,"SELECT id FROM push_notifications WHERE payload->>'action_code'='MODERATION_SANCTION_APPLIED'")),1)
  await self.db.execute(text("UPDATE user_sanctions SET starts_at=timezone('UTC',now())-interval '121 hours',ends_at=timezone('UTC',now())-interval '1 hour'"))
  self.assertEqual(await active_sanctions(self.db,self.participant.id),[])
  self.assertEqual((await maintain_moderation(self.db))['expired'],1);self.assertEqual((await maintain_moderation(self.db))['expired'],0)

 async def test_evidence_purge_respects_dispute_hold(self):
  case=await self.report();await review_case(self.db,case['id'],1,self.decision())
  await self.db.execute(text("UPDATE moderation_cases SET purge_after=timezone('UTC',now())-interval '1 day',dispute_held=true"))
  await self.db.execute(text("INSERT INTO moderation_evidence_assets(case_id,content_type,document_hash,body) VALUES(:id,'image/png',:hash,:body)"),{'id':case['id'],'hash':'c'*64,'body':b'evidence'})
  self.assertEqual((await maintain_moderation(self.db))['purged'],0)
  await self.db.execute(text('UPDATE moderation_cases SET dispute_held=false'))
  self.assertEqual((await maintain_moderation(self.db))['purged'],1)
  self.assertFalse(await rows(self.db,'SELECT id FROM moderation_evidence_assets'))
  self.assertEqual((await rows(self.db,'SELECT snapshot FROM moderation_cases'))[0]['snapshot'],{})

 async def test_policy_lock_serializes_before_external_confirmation(self):
  await policy_lock(self.db)
  second=self.engine.connect()
  conn=await second
  acquired=asyncio.Event()
  async def contender():
   async with AsyncSession(bind=conn) as other:
    await policy_lock(other);acquired.set();await other.rollback()
  task=asyncio.create_task(contender());await asyncio.sleep(.1)
  self.assertFalse(acquired.is_set())
  await self.db.close();await self.transaction.rollback()
  await asyncio.wait_for(task,2);self.assertTrue(acquired.is_set());await conn.close()
  self.transaction=await self.connection.begin()

 async def test_db_guard_denies_new_participation_after_block(self):
  from sqlalchemy.exc import DBAPIError
  await block_user(BlockUserRequest(target_user_id=self.participant.id,reason='차단'),{'user_id':self.host.id},self.db)
  with self.assertRaises(DBAPIError):
   async with self.db.begin_nested():
    self.db.add(EventParticipant(event_id=self.event.id,user_id=self.participant.id));await self.db.flush()

 async def test_api_guard_keeps_reads_and_reports_available(self):
  import jwt,httpx
  from app.config.db import get_async_db
  from datetime import timezone
  async def local_db():yield self.db
  pending=User(status=UserStatus.USER_INFO_PENDING);self.db.add(pending);await self.db.flush()
  def token(u):return jwt.encode({'user_id':u.id,'iss':'PTC','aud':'PTC','exp':datetime.now(timezone.utc)+timedelta(minutes=5)},'isolated-policy-test-key-only',algorithm='HS256')
  app.main.app.dependency_overrides[get_async_db]=local_db
  try:
   with patch('app.routes.users.JWT_SECRET_KEY','isolated-policy-test-key-only'),patch('app.middlewares.auth.JWT_SECRET_KEY','isolated-policy-test-key-only'):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.main.app),base_url='http://test') as client:
     headers={'Authorization':'Bearer '+token(pending)}
     r=await client.get('/api/terms/me/status',headers=headers);self.assertTrue(r.json()['signup_pending'])
     r=await client.post('/api/events/1/participants',headers=headers,json={})
     self.assertEqual(r.json()['code'],'SIGNUP_INCOMPLETE')
     r=await client.post('/api/moderation/reports',headers=headers,json={'target_type':'EVENT_REVIEW','target_id':self.review.id,'reason':'문의'})
     self.assertEqual(r.status_code,201)
     r=await client.get('/api/moderation/me/access',headers=headers);self.assertFalse(r.json()['general_activity_allowed'])
  finally:app.main.app.dependency_overrides.clear()

 async def test_hidden_review_does_not_remove_trust_fact_or_leak_ai_cache(self):
  from app.models.event_review_summaries import EventReviewSummaryCache
  cache=EventReviewSummaryCache(event_id=self.event.id,space_id=self.space.id,review_type='EVENT_REVIEW',locale='ko',status='SUCCESS',ai_summary='contains reported original')
  self.db.add(cache);await self.db.flush()
  case=await self.report();await set_visibility(self.db,case,True,1,'위반 확인','HIDE')
  # An upstream cumulative summary may still include a hidden earlier review.
  cache.status='SUCCESS';cache.ai_summary='unsafe upstream cumulative summary';await self.db.flush()
  await prepare_read_policy(self.db,None)
  self.assertIsNone((await self.db.execute(select(EventReviewSummaryCache))).scalar_one_or_none())
  self.assertEqual(list((await self.db.execute(select(EventReview.id))).scalars()),[])
  await prepare_read_policy(self.db,self.owner.id,preserve_review_facts=True)
  self.assertEqual(list((await self.db.execute(select(EventReview.id))).scalars()),[self.review.id])

 async def test_photo_evidence_is_independent_of_original_and_private(self):
  from io import BytesIO
  from app.services.moderation_service import copy_image_bytes
  self.review.review_images=[{'key':'files/users/test/review.png'}];await self.db.flush()
  image=b'\x89PNG\r\n\x1a\noriginal photo'
  storage=SimpleNamespace(bucket_name='test-only',get_object=lambda key:{'Body':BytesIO(image),'ContentType':'image/png'})
  with patch('app.services.moderation_service.S3FileUtil',return_value=storage):case=await self.report()
  self.review.review_images=[];self.review.deleted_at=datetime.utcnow();await self.db.flush()
  asset=(await rows(self.db,'SELECT body,content_type FROM moderation_evidence_assets WHERE case_id=:id',{'id':case['id']}))[0]
  self.assertEqual(bytes(asset['body']),image);self.assertEqual(asset['content_type'],'image/png')
  self.assertNotIn('review_images',case['snapshot']['content'])
  with self.assertRaises(HTTPException):copy_image_bytes('https://127.0.0.1/private',storage)
