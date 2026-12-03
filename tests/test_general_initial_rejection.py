"""Initial rejection uses only disposable localhost qr_test databases and synthetic users."""
import asyncio
import os
import unittest
from datetime import datetime
from unittest.mock import AsyncMock, patch
from sqlalchemy import select, text, update
from app.models.event_deliberations import EventDeliberation
from app.models.event_deliberation_peer_opinions import EventDeliberationPeerOpinion
from app.models.event_participants import EventParticipant
from app.models.events import Event
from app.models.push_notifications import PushNotification
from app.models.space_calendar_entries import SpaceCalendarEntry
from app.routes import deliberations as routes, events
from app.routes.users import generate_jwt_token
from tests.test_light_review_consent import LightReviewConsentTests

@unittest.skipUnless(os.getenv('QR_CHECKIN_TEST_DATABASE_URL'), 'Requires disposable local PostgreSQL')
class InitialRejectionTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(LightReviewConsentTests.setUpClass.__func__)
    asyncTearDown = LightReviewConsentTests.asyncTearDown
    async def asyncSetUp(self):
        await LightReviewConsentTests.asyncSetUp(self)
        await self.db.execute(update(Event).where(Event.id==self.event_id).values(status='deliberation_requested',proposal_check_status='GENERAL_DELIBERATION'))
        await self.db.execute(update(EventDeliberation).where(EventDeliberation.id==self.review_id).values(status='REQUESTED',approval_context={}))
        self.peer_id=self.visitor.id
        self.peer_token=generate_jwt_token(self.peer_id,'synthetic-peer@example.invalid')
        self.opinion=EventDeliberationPeerOpinion(deliberation_id=self.review_id,peer_user_id=self.peer_id,status='DRAFT')
        self.owner_opinion=EventDeliberationPeerOpinion(deliberation_id=self.review_id,peer_user_id=self.owner_id,status='DRAFT')
        self.db.add_all([self.opinion,self.owner_opinion])
        event=await self.db.get(Event,self.event_id)
        self.db.add(SpaceCalendarEntry(space_id=self.space.id,event_id=self.event_id,entry_type='BOOKING',start_at=event.activity_start_at,end_at=event.activity_end_at,is_active=True))
        self.db.add(EventParticipant(event_id=self.event_id,user_id=self.peer_id,participant_count=1,application_status='APPROVED'))
        for uid,code in [(self.owner_id,'PEER_SUPPORT_REQUEST'),(self.peer_id,'PEER_SUPPORT_REQUEST'),(self.proposer_id,'PROPOSER_OPTION_SELECTION_REQUIRED')]:
            self.db.add(PushNotification(user_id=uid,title='synthetic request',body='fixture',notification_type='EVENT_STATUS_CHANGED',payload={'event_id':self.event_id,'deliberation_id':self.review_id,'action_code':code}))
        await self.db.commit()
        self.enterContext(patch.object(routes,'_run_peer_opinion_post_submit_work',new_callable=AsyncMock))
    def headers(self,token=None):return {'Authorization':'Bearer '+(token or self.token)}
    async def reject(self,token=None,reason='synthetic initial rejection'):
        return await self.client.post(f'/api/deliberations/{self.review_id}/reject',headers=self.headers(token),json={'reject_reason':reason})
    async def peer_write(self,draft=False):
        method=self.client.put if draft else self.client.post
        suffix='draft' if draft else 'submit'
        return await method(f'/api/deliberations/{self.review_id}/peer-opinions/me/{suffix}',headers=self.headers(self.peer_token),json={'ecs_opinion':'synthetic opinion'})
    async def summary(self,token=None):
        return await self.client.get(f'/api/deliberations/{self.review_id}/peer-proposal-summary',headers=self.headers(token))
    async def test_owner_flag_and_role_and_stage_boundaries(self):
        for status,expected in [('REQUESTED',True),('IN_REVIEW',True),('PROVIDER_DECISION_PENDING',False),('PROPOSER_CONDITION_PENDING',False),('COMPLETED',False),('REJECTED',False)]:
            await self.db.execute(update(EventDeliberation).where(EventDeliberation.id==self.review_id).values(status=status));await self.db.commit()
            self.assertEqual((await self.summary()).json()['deliberation']['can_reject_space_usage'],expected,status)
        for token in [self.peer_token,self.proposer_token]:
            self.assertFalse((await self.summary(token)).json()['deliberation']['can_reject_space_usage'])
    async def test_initial_rejection_results_audit_and_notification_retarget(self):
        result=(await self.reject()).json();self.assertEqual(result.get('status'),'REJECTED',result)
        self.assertEqual(result['rejection_stage'],'INITIAL');self.assertEqual(result['rejection_reason'],'synthetic initial rejection')
        async with self.sessions() as db:
            event=await db.get(Event,self.event_id);self.assertEqual(event.lifecycle_status,'REJECTED')
            self.assertEqual((await db.scalars(select(EventParticipant.application_status).where(EventParticipant.event_id==self.event_id))).one(),'REJECTED')
            self.assertFalse((await db.scalars(select(SpaceCalendarEntry.is_active).where(SpaceCalendarEntry.event_id==self.event_id))).one())
            notices=list((await db.scalars(select(PushNotification).where(PushNotification.payload['event_id'].astext==str(self.event_id)))).all())
            results=[n for n in notices if n.action_code=='EVENT_SPACE_USAGE_REJECTED']
            self.assertEqual({n.user_id for n in results},{self.peer_id,self.proposer_id})
            for notice in results:
                self.assertIn('synthetic initial rejection',notice.body);self.assertEqual(notice.payload['rejection_stage'],'INITIAL')
            for notice in notices:
                if notice.action_code in {'PEER_SUPPORT_REQUEST','PROPOSER_OPTION_SELECTION_REQUIRED'}:
                    self.assertTrue(notice.payload['action_completed']);self.assertTrue(notice.target_endpoint.endswith('/peer-proposal-summary'))
            count=(await db.execute(text("SELECT count(*) FROM moderation_audits WHERE action='GENERAL_DELIBERATION_INITIAL_REJECTED'"))).scalar_one();self.assertEqual(count,1)
        summary=(await self.summary(self.peer_token)).json();self.assertTrue(summary['review_closed']);self.assertFalse(summary['can_submit_peer_opinion']);self.assertEqual(summary['review_status_label'],'종료된 조정')
        again=(await self.reject()).json();self.assertEqual(again.get('code'),'SPACE_USAGE_REJECTION_NOT_AVAILABLE')
    async def test_saved_opinion_preserved_and_late_writes_blocked(self):
        self.assertEqual((await self.peer_write()).json()['status'],'SUBMITTED');await self.reject()
        for draft in [True,False]:self.assertEqual((await self.peer_write(draft)).json().get('code'),'PEER_OPINION_NOT_AVAILABLE')
        summary=(await self.summary(self.peer_token)).json();self.assertEqual(summary['my_opinion']['submitted_payload']['ecs_opinion'],'synthetic opinion')
    async def test_closed_adjustment_cannot_write_through_evidence_review(self):
        await self.reject()
        response=await self.client.post(f'/api/deliberations/{self.review_id}/peer-evidence-review/me',headers=self.headers(self.peer_token),json={'decision':'CONFIRMED'})
        self.assertEqual(response.json().get('code'),'PEER_OPINION_NOT_AVAILABLE')
        async with self.sessions() as db:
            opinion=await db.get(EventDeliberationPeerOpinion,self.opinion.id)
            self.assertEqual(opinion.status,'DRAFT')
            notices=(await db.scalars(select(PushNotification).where(PushNotification.payload['action_code'].astext=='PROPOSER_EVIDENCE_REVIEW_RESULT'))).all()
            self.assertEqual(notices,[])

    async def test_completed_use_still_accepts_normal_evidence_review(self):
        await self.db.execute(update(EventDeliberation).where(EventDeliberation.id==self.review_id).values(status='COMPLETED'))
        await self.db.execute(update(Event).where(Event.id==self.event_id).values(status='risk_completed',lifecycle_status='EVENT_COMPLETED'))
        await self.db.commit()
        response=await self.client.post(f'/api/deliberations/{self.review_id}/peer-evidence-review/me',headers=self.headers(self.peer_token),json={'decision':'CONFIRMED'})
        self.assertEqual(response.json().get('decision'),'CONFIRMED',response.json())

    async def test_no_assigned_peer_means_only_proposer_notified(self):
        await self.db.execute(update(EventDeliberationPeerOpinion).where(EventDeliberationPeerOpinion.peer_user_id==self.peer_id).values(deleted_at=datetime.utcnow()))
        await self.db.execute(update(EventParticipant).where(EventParticipant.event_id==self.event_id).values(deleted_at=datetime.utcnow()));await self.db.commit();await self.reject()
        async with self.sessions() as db:
            ids=(await db.scalars(select(PushNotification.user_id).where(PushNotification.payload['action_code'].astext=='EVENT_SPACE_USAGE_REJECTED'))).all();self.assertEqual(ids,[self.proposer_id])
    async def test_non_peer_participant_result_uses_accessible_event_route(self):
        self.db.add(EventParticipant(event_id=self.event_id,user_id=self.other.id,participant_count=1,application_status='APPLIED'))
        await self.db.commit();await self.reject()
        async with self.sessions() as db:
            notice=(await db.scalars(select(PushNotification).where(PushNotification.user_id==self.other.id,PushNotification.payload['action_code'].astext=='EVENT_SPACE_USAGE_REJECTED'))).one()
            self.assertEqual(notice.target_endpoint,f'/api/events/{self.event_id}')

    async def test_owner_and_peer_same_person_not_double_notified(self):
        await self.reject()
        async with self.sessions() as db:
            ids=(await db.scalars(select(PushNotification.user_id).where(PushNotification.payload['action_code'].astext=='EVENT_SPACE_USAGE_REJECTED'))).all();self.assertEqual(len(ids),len(set(ids)));self.assertNotIn(self.owner_id,ids)
    async def test_non_owner_and_blank_reason_and_closed_stages_rejected(self):
        self.assertEqual((await self.reject(self.peer_token)).json().get('code'),'SPACE_USAGE_REJECTION_FORBIDDEN')
        self.assertEqual((await self.reject(reason='   ')).json().get('code'),'REJECTION_REASON_REQUIRED')
        for status in ['PROVIDER_DECISION_PENDING','PROPOSER_CONDITION_PENDING','COMPLETED','CANCELLED','REJECTED']:
            await self.db.execute(update(EventDeliberation).where(EventDeliberation.id==self.review_id).values(status=status));await self.db.commit()
            self.assertEqual((await self.reject()).json().get('code'),'SPACE_USAGE_REJECTION_NOT_AVAILABLE')
    async def test_payment_lifecycle_blocks_stale_active_deliberation(self):
        await self.db.execute(update(Event).where(Event.id==self.event_id).values(lifecycle_status='PAYMENT_COMPLETED'));await self.db.commit()
        self.assertFalse((await self.summary()).json()['deliberation']['can_reject_space_usage'])
        self.assertEqual((await self.reject()).json().get('code'),'SPACE_USAGE_REJECTION_NOT_AVAILABLE')
    async def test_concurrent_duplicate_reject_only_notifies_once(self):
        responses=await asyncio.gather(self.reject(),self.reject())
        self.assertEqual(sum(r.json().get('status')=='REJECTED' for r in responses),1)
        async with self.sessions() as db:
            ids=(await db.scalars(select(PushNotification.user_id).where(PushNotification.payload['action_code'].astext=='EVENT_SPACE_USAGE_REJECTED'))).all();self.assertEqual(len(ids),2)
    async def test_opinion_wins_lock_then_rejection_preserves_opinion(self):
        locked=asyncio.Event();release=asyncio.Event();original=routes._lock_peer_deliberation
        async def held(session,id):
            d=await original(session,id);locked.set();await release.wait();return d
        with patch.object(routes,'_lock_peer_deliberation',side_effect=held):
            peer=asyncio.create_task(self.peer_write());await asyncio.wait_for(locked.wait(),5)
            rejection=asyncio.create_task(self.reject());await asyncio.sleep(.05);self.assertFalse(rejection.done());release.set()
            a,b=await asyncio.wait_for(asyncio.gather(peer,rejection),10)
        self.assertEqual(a.json().get('status'),'SUBMITTED');self.assertEqual(b.json().get('status'),'REJECTED')
        self.assertEqual((await self.summary(self.peer_token)).json()['my_opinion']['status'],'SUBMITTED')
    async def test_rejection_wins_lock_then_opinion_is_blocked(self):
        locked=asyncio.Event();release=asyncio.Event();original=routes.audit
        async def held(*args,**kwargs):
            locked.set();await release.wait();return await original(*args,**kwargs)
        with patch.object(routes,'audit',side_effect=held):
            rejection=asyncio.create_task(self.reject());await asyncio.wait_for(locked.wait(),5)
            peer=asyncio.create_task(self.peer_write());await asyncio.sleep(.05);self.assertFalse(peer.done());release.set()
            a,b=await asyncio.wait_for(asyncio.gather(rejection,peer),10)
        self.assertEqual(a.json().get('status'),'REJECTED');self.assertEqual(b.json().get('code'),'PEER_OPINION_NOT_AVAILABLE')
    async def test_rejection_wins_before_option_selection(self):
        locked=asyncio.Event();release=asyncio.Event();original=routes.audit
        async def held(*args,**kwargs):
            locked.set();await release.wait();return await original(*args,**kwargs)
        with patch.object(routes,'audit',side_effect=held):
            rejection=asyncio.create_task(self.reject());await asyncio.wait_for(locked.wait(),5)
            selection=asyncio.create_task(self.client.post(f'/api/deliberations/{self.review_id}/proposer-option-selection',headers=self.headers(self.proposer_token),json={'selected_option':'B'}))
            await asyncio.sleep(.05);self.assertFalse(selection.done());release.set()
            a,b=await asyncio.wait_for(asyncio.gather(rejection,selection),10)
        self.assertEqual(a.json().get('status'),'REJECTED');self.assertEqual(b.json().get('code'),'PROPOSER_OPTION_NOT_AVAILABLE')
        self.assertEqual((await self.summary()).json()['deliberation']['status'],'REJECTED')

    async def test_selected_option_uses_existing_final_decision_path(self):
        response=await self.client.post(f'/api/deliberations/{self.review_id}/proposer-option-selection',headers=self.headers(self.proposer_token),json={'selected_option':'B'})
        self.assertEqual(response.json().get('status'),'PROVIDER_DECISION_PENDING',response.json())
        summary=(await self.summary()).json()['deliberation'];self.assertFalse(summary['can_reject_space_usage']);self.assertTrue(summary['can_submit_provider_decision'])
        self.assertEqual((await self.reject()).json().get('code'),'SPACE_USAGE_REJECTION_NOT_AVAILABLE')

    async def test_stale_background_object_cannot_reopen_rejection(self):
        async with self.sessions() as stale:
            d=await stale.get(EventDeliberation,self.review_id);await self.reject()
            with patch.object(routes.api_and_d_client,'summarize_deliberation_ecs',new_callable=AsyncMock) as external:
                progress=await routes._sync_peer_opinions_progress_to_api_and_d(stale,deliberation=d)
                ready,_=await routes._finalize_peer_summaries_if_ready(stale,deliberation=d,trigger_user_id=self.peer_id)
                self.assertFalse(ready);self.assertIn('skipped_reason',progress);external.assert_not_awaited();self.assertEqual(d.status,'REJECTED')
    async def test_rejected_proposal_does_not_dedupe_new_application(self):
        await self.reject()
        async with self.sessions() as db:
            event=await db.get(Event,self.event_id);self.assertIsNone(await events._find_recent_duplicate_event(db,event))
