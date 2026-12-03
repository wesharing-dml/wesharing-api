"""Policy acceptance checks against a disposable PostgreSQL, never a deployment DB."""
import asyncio
import json
import os
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

import app.main
from app.config.db import get_async_db
from app.models import Base
from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_live_issues import EventLiveIssue
from app.models.event_reviews import EventReview
from app.models.apind_rule_change_proposals import ApindRuleChangeProposal
from app.models.events import Event
from app.models.operating_history import OperatingCase, OperatingCaseRevision, OperatingDecision, OperatingEvaluation, OperatingFoodNotice, OperatingOutbox, OperatingRuleProposal
from app.models.space_rule_set_histories import SpaceRuleSetHistory
from app.models.space_rule_sets import SpaceRuleSet
from app.models.spaces import Space
from app.models.users import User
from app.routes import spaces as space_routes
from app.routes.users import generate_jwt_token
from app.schemas.operating_history import OperatingCaseRequest
from app.schemas.spaces import SpaceRuleChangeDecisionRequest
from app.services import operating_history_service as service
from app.services.policy_access_service import enforce_activity_access

URL = os.getenv('OPERATING_HISTORY_TEST_DATABASE_URL')


class PolicyMathTests(unittest.TestCase):
    def facts(self, outcome='NORMAL', **updates):
        result = {'event_id':1,'revision':1,'outcome':outcome,'problems':[]}
        result.update(updates)
        return result

    def test_all_score_buckets_and_clamp(self):
        for normal, expected in [(0,0),(1,-2),(2,-2),(3,-5),(5,-5)]:
            r=service.reference_result(57,[self.facts() for _ in range(normal)],[],[])
            self.assertEqual(r['risk_adjustment'],expected)
            self.assertEqual(r['reference_safety_score'],57-expected)
        for problems, expected in [(1,2),(2,5),(5,5)]:
            r=service.reference_result(57,[self.facts('PROBLEM', problems=[{'issue_id':n}]) for n in range(problems)],[],[])
            self.assertEqual(r['risk_adjustment'],expected)
        self.assertEqual(service.reference_result(99,[self.facts()]*5,[],[])['reference_safety_score'],100)
        self.assertEqual(service.reference_result(1,[self.facts('PROBLEM',problems=[{'issue_id':1}])]*2,[],[])['reference_safety_score'],0)

    def test_s4_duplicates_hold_and_no_normal_bonus(self):
        problem=self.facts('PROBLEM',problems=[{'issue_id':7},{'issue_id':7}])
        r=service.reference_result(57,[problem,self.facts(),self.facts(),self.facts()],[],[7])
        self.assertEqual((r['risk_adjustment'],r['counts']['s4_duplicate']),(0,1))
        r=service.reference_result(57,[problem],[],None)
        self.assertEqual((r['status'],r['reference_safety_score']),('HOLD',57))
        self.assertEqual(service.reference_result(None,[],[],None)['status'],'BASE_SCORE_UNAVAILABLE')

    def test_time_bins_kst_and_exact_boundaries(self):
        for a,b,want in [('06:00','18:00','DAY'),('18:00','22:00','EVENING'),('21:59','22:00','EVENING'),('21:59','22:01','NIGHT'),('05:59','06:01','NIGHT')]:
            self.assertEqual(service.time_bin('2026-10-18T'+a+':00+09:00','2026-10-18T'+b+':00+09:00'),want)

    def test_half_up_capacity_steps_and_no_cooking_rule(self):
        self.assertEqual(service.default_value('max_capacity',10,'RELAX'),11)
        self.assertEqual(service.default_value('max_capacity',30,'RELAX'),32)
        self.assertEqual(service.default_value('max_capacity',30,'TIGHTEN'),28)
        self.assertEqual(service.default_value('food_policy_code','NO_FOOD_DRINK','RELAX'),'MEALS_ALLOWED')
        self.assertIsNone(service.default_value('food_policy_code','MEALS_ALLOWED','RELAX'))
        self.assertIn('ONLY_ADJACENT_POLICY_STEP_ALLOWED',service.value_errors('alcohol_policy_code','NO_ALCOHOL','ALCOHOL_ALLOWED','RELAX',{'alcohol_max':'ALCOHOL_ALLOWED'}))

    def test_capacity_limit_removed_without_removing_input_time_or_alcohol_guards(self):
        for limits in ({}, {'max_capacity': 10}):
            self.assertEqual(service.value_errors('max_capacity', 10, 11, 'RELAX', limits), [])
        for value in (0, -1, True, '11', 2):
            self.assertEqual(service.value_errors('max_capacity', 10, value, 'RELAX', {}, minimum=3), ['INVALID_CAPACITY'])
        self.assertIn('OPERATING_TIME_LIMIT_UNCONFIRMED_OR_EXCEEDED',
                      service.value_errors('operation_end', '18:00', '18:30', 'RELAX', {}))
        self.assertIn('ALCOHOL_LIMIT_UNCONFIRMED_OR_EXCEEDED',
                      service.value_errors('alcohol_policy_code', 'NO_ALCOHOL', 'LIMITED_ALCOHOL', 'RELAX', {}))

    def test_selected_activity_type_set_matches_not_order_or_subset(self):
        actual={'participants':10,'start_at':'2026-10-18T09:00:00+09:00','end_at':'2026-10-18T10:00:00+09:00','food':'없음','alcohol':'없음','amplified_audio':False}
        f={'rule_verified':True,'rule_revision':{'revision_id':3},'actual':actual,'approved':actual,'categories':['워크숍','교육'],'structural_context':{}}
        self.assertIsNone(service.comparable(f,{**actual,'categories':['교육','워크숍']},{}))
        self.assertEqual(service.comparable(f,{**actual,'categories':['교육']},{}),'ACTIVITY_TYPES_DIFFER')
        for people,want in [(8,None),(12,None),(7,'PARTICIPANTS_OUTSIDE_20_PERCENT'),(13,'PARTICIPANTS_OUTSIDE_20_PERCENT')]:
            self.assertEqual(service.comparable(f,{**actual,'categories':f['categories'],'participants':people},{}),want)

    def test_unapproved_and_historical_snacks_are_not_meals_evidence(self):
        a={'participants':10,'start_at':'2026-10-18T09:00:00+09:00','end_at':'2026-10-18T10:00:00+09:00','food':'간단한 다과','alcohol':'없음','amplified_audio':False}
        f={'outcome':'NORMAL','actual':a,'approved':dict(a),'food_semantics':'LEGACY'}
        self.assertFalse(service.direct_evidence(f,'food_policy_code','MEALS_ALLOWED'))
        f['food_semantics']=service.POLICY
        self.assertTrue(service.direct_evidence(f,'food_policy_code','MEALS_ALLOWED'))
        f['approved']['food']='없음'
        self.assertFalse(service.direct_evidence(f,'food_policy_code','MEALS_ALLOWED'))


@unittest.skipUnless(URL,'requires disposable operating_history_test database')
class OperatingPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url=make_url(URL)
        if url.host not in {'127.0.0.1','localhost'} or url.database != 'operating_history_test':
            raise RuntimeError('Only disposable localhost operating_history_test is allowed')
        self.engine=create_async_engine(URL,hide_parameters=True)
        async with self.engine.begin() as conn:
            await conn.execute(text('CREATE EXTENSION IF NOT EXISTS pg_trgm'))
            await conn.run_sync(Base.metadata.create_all)
        self.connection=await self.engine.connect()
        self.transaction=await self.connection.begin()
        self.db=AsyncSession(bind=self.connection,expire_on_commit=False,join_transaction_mode='create_savepoint')
        self.owner=User(nickname='operating owner fixture',status='ACTIVE')
        self.proposer=User(nickname='operating proposer fixture',status='ACTIVE')
        self.other=User(nickname='operating unrelated fixture',status='ACTIVE')
        self.db.add_all([self.owner,self.proposer,self.other]);await self.db.flush()
        self.space=Space(space_id='operating-fixture-'+uuid4().hex,name='fixture',space_type='실내',address='fixture',owner_id=f'u_{self.owner.id}',status='completed',amenities={},accessibility={},sensors={},rating=0,max_capacity=10,min_capacity=1,opening_hours={'monday':'09:00-18:00'},space_infos={'operating_limits':{'max_capacity':30,'earliest_start':'08:00','latest_end':'20:00','alcohol_max':'ALCOHOL_ALLOWED'}})
        self.db.add(self.space);await self.db.flush()
        self.rule=SpaceRuleSet(space_id=self.space.id,status='completed',is_active=True,admin_rules={'max_capacity':10,'min_capacity':1,'operation_hours':'09:00-18:00','food_policy_code':'NO_FOOD_DRINK','alcohol_policy_code':'NO_ALCOHOL'})
        self.db.add(self.rule);await self.db.flush()
        self.space,self.rule=await service.load_space(self.db,self.space.id)
        from app.routes.spaces import _ensure_initial_rule_revision,_rule_set_snapshot
        self.initial=await _ensure_initial_rule_revision(self.db,rule_set=self.rule,snapshot=_rule_set_snapshot(self.rule),created_by_user_id=self.owner.id)
        async def database(): yield self.db
        app.main.app.dependency_overrides[get_async_db]=database
        app.main.app.dependency_overrides[enforce_activity_access]=lambda:None
        self.enterContext(patch('app.middlewares.auth.AuthMiddleware._verify_did_token',new_callable=AsyncMock,return_value=None))
        self.enterContext(patch.object(space_routes,'_require_space_owner_did_verified',new_callable=AsyncMock,return_value=None))
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app.main.app),base_url='http://fixture')
        self.headers=lambda user:{'Authorization':'Bearer '+generate_jwt_token(user.id,'fixture@example.invalid')}

    async def asyncTearDown(self):
        await self.client.aclose();app.main.app.dependency_overrides.clear()
        await self.db.close()
        if self.transaction.is_active: await self.transaction.rollback()
        await self.connection.close();await self.engine.dispose()

    async def event(self,days=1,participants=14):
        start=(service.now()-timedelta(days=days)).replace(hour=0,minute=0,second=0,microsecond=0)
        e=Event(space_id=self.space.id,proposer_id=self.proposer.id,activity_date=start.strftime('%Y-%m-%d'),start_time='09:00',end_time='10:00',activity_start_at=start,activity_end_at=start+timedelta(hours=1),title='fixture',expected_participants=participants,categories=['워크숍','교육'],equipment_types=[],food_policy='없음',alcohol_policy='없음',status='risk_completed',proposal_check_status='AUTO_PASS',lifecycle_status='EVENT_COMPLETED',risk_assess_result={'risk_score':43,'safety_score':57})
        self.db.add(e);await self.db.flush();await service.freeze_submission(self.db,e,self.space)
        service.record_approved_conditions(e)
        # Synthetic, already approved event exception: actual must remain inside final approved conditions.
        checkout=EventAttendanceLog(event_id=e.id,user_id=self.proposer.id,source='QR',status='CHECKED_OUT',checked_in_at=start,checked_out_at=start+timedelta(hours=1),metadata_json={'completion_review':{'decision':'APPROVED'},'checkout':{'images':[{'key':'fixture/a.jpg'},{'key':'fixture/b.jpg'}]}})
        review=EventReview(event_id=e.id,user_id=self.proposer.id,overall_experience_rating=4,space_suitability='good_fit')
        self.db.add_all([checkout,review]);await self.db.flush()
        checkout._fixture_review_id=review.id
        return e,checkout,review

    def request(self,e,checkout,source=None,fields=('max_capacity',),direction='RELAX',**kw):
        data={'expected_revision':0,'outcome':'NORMAL','actual':{**service.event_conditions(e)},'evidence':[{'type':'CHECKOUT','id':checkout.id}], 'opinions':[{'field':f,'direction':direction,'source':source or {'type':'REVIEW','id':checkout._fixture_review_id}} for f in fields]}
        data['actual'].pop('categories',None)
        data.update(kw)
        return OperatingCaseRequest.model_validate(data)

    async def seed(self,count=5,fields=('max_capacity',)):
        events=[]
        for index in range(count):
            e,c,r=await self.event(index+1)
            # Different approved rule versions stay eligible.
            snap=deepcopy(e.submitted_rule_snapshot);snap['revision']={**snap['revision'],'revision_id':index+100,'major_version':index+1};e.submitted_rule_snapshot=snap
            source={'type':'REVIEW','id':r.id}
            await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c,source,fields=fields))
            events.append((e,c,r))
        await self.db.flush();return events

    async def ready(self,fields=('max_capacity',)):
        await self.seed(fields=fields)
        proposals=await service.refresh_proposals(self.db,self.space,self.rule)
        p=next(p for p in proposals if p.status=='OPEN')
        return p

    async def apind_review(self,changes=None,seed=True):
        if seed:await self.seed()
        from app.services.rule_change_apind_service import dml_proposal_id_from_apind
        origin='rcp_'+uuid4().hex
        source=ApindRuleChangeProposal(space_id=self.space.id,apind_space_id=self.space.space_id,
            apind_proposal_id=origin,dml_proposal_id=dml_proposal_id_from_apind(origin),
            proposed_changes=changes or [{'field_key':'max_capacity','proposed_value':11}])
        self.db.add(source);await self.db.flush()
        _,_,review,_=await service.get_apind_review(self.db,self.space.id,origin,self.owner.id)
        return source,review

    def decision(self,p,selected=None,**changes):
        data={'decision':'APPLY','request_id':str(uuid4()),'evidence_version':p.evidence_version,'baseline_revision_id':p.baseline_revision_id,'selected_items':selected or [{'item_id':'max_capacity:RELAX'}]}
        data.update(changes);return SpaceRuleChangeDecisionRequest.model_validate(data)

    async def test_reference_distinguishes_unrecorded_results_from_confirmed_cases(self):
        first, checkout, _ = await self.event(1)
        await self.event(2)
        target, _, _ = await self.event(-1)
        response = await self.client.get(f'/api/events/{target.id}/operating-reference', headers=self.headers(self.proposer))
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result['status'], 'NO_CASES')
        self.assertEqual(result['counts']['normal'], 0)
        self.assertEqual(result['counts']['insufficient'], 0)
        self.assertEqual(result['collection']['completed_event_count'], 2)
        self.assertEqual(result['collection']['recorded_result_count'], 0)
        self.assertEqual(result['collection']['pending_result_count'], 2)
        self.assertEqual(result['cases'], [])
        self.assertNotIn('event_id', result['collection'])
        await service.save_case(self.db, first, self.space, self.owner.id, self.request(first, checkout))
        response = await self.client.get(f'/api/events/{target.id}/operating-reference', headers=self.headers(self.proposer))
        result = response.json()
        self.assertEqual(result['counts']['normal'], 1)
        self.assertEqual(result['collection']['recorded_result_count'], 1)
        self.assertEqual(result['collection']['pending_result_count'], 1)

    async def test_completion_review_requires_explicit_actual_result_to_collect_case(self):
        event, checkout, _ = await self.event(1)
        url = f'/api/events/{event.id}/completion-review'
        response = await self.client.patch(url, headers=self.headers(self.owner), json={'decision': 'FACT_MATCHED'})
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result['provider_review']['decision'], 'FACT_MATCHED')
        self.assertEqual(result['operating_result_status'], 'NOT_RECORDED')
        self.assertTrue(result['operating_result_required'])
        self.assertEqual(result['operating_result_revision'], 0)
        self.assertEqual(result['operating_result_endpoint'], f'/api/events/{event.id}/operating-result')
        self.assertEqual((await self.db.execute(select(func.count()).select_from(OperatingCase))).scalar(), 0)
        body = {'decision': 'FACT_MATCHED', 'operating_result': self.request(event, checkout).model_dump(mode='json')}
        response = await self.client.patch(url, headers=self.headers(self.owner), json=body)
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result['operating_result_status'], 'NORMAL')
        self.assertFalse(result['operating_result_required'])
        self.assertEqual(result['operating_result_revision'], 1)
        self.assertEqual((await self.db.execute(select(func.count()).select_from(OperatingCase))).scalar(), 1)

    async def test_early_completion_can_confirm_before_scheduled_end(self):
        event, checkout, _ = await self.event(1)
        ended = service.now() - timedelta(minutes=1)
        event.activity_start_at = ended - timedelta(minutes=5)
        event.activity_end_at = service.now() + timedelta(hours=1)
        event.early_ended_at = ended
        await self.db.flush()
        actual = service.event_conditions(event)
        actual.pop("categories", None)
        actual["end_at"] = service.iso(ended)
        request = self.request(event, checkout, actual=actual)
        response = await self.client.patch(f'/api/events/{event.id}/completion-review',
            headers=self.headers(self.owner), json={"decision": "FACT_MATCHED", "operating_result": request.model_dump(mode="json")})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["operating_result_status"], "NORMAL")

    async def test_early_completion_default_retention_uses_actual_end(self):
        event, checkout, _ = await self.event(1)
        ended = service.now() - timedelta(minutes=1)
        event.activity_end_at = service.now() + timedelta(hours=1)
        event.early_ended_at = ended
        await service.save_case(self.db, event, self.space, self.owner.id,
            self.request(event, checkout, outcome="INSUFFICIENT", actual=None, reason="fixture"))
        record = (await self.db.execute(select(OperatingCase).where(OperatingCase.event_id == event.id))).scalar_one()
        self.assertEqual(record.ended_at, ended)
        self.assertEqual(record.expires_at, ended + timedelta(days=180))

    async def test_early_completion_still_rejects_future_actual_result(self):
        event, checkout, _ = await self.event(1)
        event.early_ended_at = service.now() - timedelta(minutes=1)
        event.activity_end_at = service.now() + timedelta(hours=1)
        with self.assertRaises(HTTPException) as caught:
            await service.save_case(self.db, event, self.space, self.owner.id, self.request(event, checkout))
        self.assertEqual(caught.exception.detail["code"], "OPERATING_ACTUAL_IN_FUTURE")

    async def test_early_end_marker_does_not_allow_unfinished_or_future_events(self):
        event, checkout, _ = await self.event(1)
        for status, ended in [("EVENT_IN_PROGRESS", service.now()-timedelta(minutes=1)),
                              ("EVENT_COMPLETED", service.now()+timedelta(hours=1))]:
            with self.subTest(status=status):
                event.lifecycle_status, event.early_ended_at = status, ended
                with self.assertRaises(HTTPException) as caught:
                    await service.save_case(self.db, event, self.space, self.owner.id,
                        self.request(event, checkout, outcome="INSUFFICIENT", actual=None, reason="fixture"))
                self.assertEqual(caught.exception.detail["code"], "OPERATING_EVENT_NOT_COMPLETED")

    async def test_case_owner_correction_revision_and_no_raw_copies(self):
        e,c,r=await self.event()
        facts=await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c))
        self.assertEqual(facts['revision'],1)
        self.assertNotIn('fixture/a.jpg',json.dumps(facts));self.assertNotIn('rule_set',facts)
        with self.assertRaises(HTTPException): await service.save_case(self.db,e,self.space,self.other.id,self.request(e,c))
        with self.assertRaises(HTTPException): await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c))
        changed=self.request(e,c,expected_revision=1,correction_reason='verified headcount correction')
        changed.actual.participants=13
        await service.save_case(self.db,e,self.space,self.owner.id,changed)
        self.assertEqual((await self.db.execute(select(func.count()).select_from(OperatingCaseRevision))).scalar(),2)
        self.assertEqual(e.expected_participants,14)

    async def test_missing_evidence_is_insufficient_not_problem(self):
        e,c,_=await self.event();c.metadata_json={'completion_review':{'decision':'REJECTED'},'checkout':{'images':[]}}
        with self.assertRaises(HTTPException): await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c))
        req=OperatingCaseRequest(expected_revision=0,outcome='INSUFFICIENT',reason='required images missing')
        await service.save_case(self.db,e,self.space,self.owner.id,req)
        self.assertEqual((await self.db.execute(select(OperatingCase))).scalar_one().facts['outcome'],'INSUFFICIENT')

    async def test_cross_version_counts_partial_apply_and_retry(self):
        p=await self.ready(fields=('max_capacity','food_policy_code'))
        capacity=next(i for i in p.items if i['field_key']=='max_capacity')
        self.assertEqual(capacity['status'],'READY');self.assertEqual(capacity['evidence']['comparable_operation_count'],5)
        req=self.decision(p)
        result=await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        self.assertEqual(self.rule.admin_rules['max_capacity'],11)
        self.assertEqual(self.rule.admin_rules['food_policy_code'],'NO_FOOD_DRINK')
        again=await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        self.assertEqual(again,result)
        self.assertEqual((await self.db.execute(select(func.count()).select_from(OperatingDecision))).scalar(),1)
        self.assertTrue(any(i['field_key']=='food_policy_code' and i['status']=='NEEDS_REVIEW' for i in p.items))
        self.assertEqual((await self.db.execute(select(func.count()).select_from(OperatingOutbox).where(OperatingOutbox.action_key.like('decision:%')))).scalar(),1)
        with self.assertRaises(HTTPException):
            await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req.model_copy(update={'comment':'different body'}))

    async def test_atomic_failure_keeps_every_value(self):
        p=await self.ready(fields=('max_capacity','food_policy_code'))
        req=self.decision(p,selected=[{'item_id':'max_capacity:RELAX'},{'item_id':'food_policy_code:RELAX'}])
        with self.assertRaises(HTTPException) as caught: await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        self.assertEqual(caught.exception.detail['code'],'OPERATING_SELECTION_INVALID')
        self.assertEqual(self.rule.admin_rules['max_capacity'],10)
        self.assertEqual((await self.db.execute(select(func.count()).select_from(OperatingDecision))).scalar(),0)

    async def test_partial_capacity_apply_preserves_unselected_minimum_and_hours(self):
        p=await self.ready()
        self.space.min_capacity=3
        self.space.opening_hours={'monday':'10:00-17:00'}
        await self.db.flush()
        req=self.decision(p)
        await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        self.assertEqual(self.space.max_capacity,11)
        self.assertEqual(self.space.min_capacity,3)
        self.assertEqual(self.space.opening_hours,{'monday':'10:00-17:00'})
        queued=(await self.db.execute(select(OperatingOutbox).where(OperatingOutbox.action_key==f'decision:{self.space.id}:{self.owner.id}:{req.request_id}'))).scalar_one()
        self.assertEqual(queued.payload['actual_applied_values'],{'max_capacity':11})

    async def test_edit_uses_actual_value_and_reason_and_approved_operation(self):
        p=await self.ready();req=self.decision(p,selected=[{'item_id':'max_capacity:RELAX','value':12}],comment='approved and actual operation checked')
        result=await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        self.assertEqual(result['actual_applied_values'],{'max_capacity':12})
        history=await self.db.get(SpaceRuleSetHistory,result['applied_history_id'])
        self.assertEqual(history.after['space_rule_change']['actual_applied_values'],{'max_capacity':12})

    async def test_evidence_change_requires_reload(self):
        events=await self.seed();p=(await service.refresh_proposals(self.db,self.space,self.rule))[0];req=self.decision(p)
        e,c,_=events[0]
        await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c,expected_revision=1,correction_reason='confirmed revised evidence'))
        with self.assertRaises(HTTPException) as caught: await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        self.assertEqual(caught.exception.detail['code'],'OPERATING_EVIDENCE_CHANGED')
        self.assertEqual(self.rule.admin_rules['max_capacity'],10)

    async def test_reference_is_separate_and_prior_evaluation_preserved(self):
        events=await self.seed();target,_,_=await self.event(-2)
        original=deepcopy(target.risk_assess_result)
        r=await service.evaluate_reference(self.db,target,self.space)
        self.assertEqual((r['base_safety_score'],r['reference_safety_score'],r['counts']['selected']),(57,62,5))
        e,c,_=events[0]
        await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c,expected_revision=1,correction_reason='actual conditions reconfirmation required',needs_reconfirmation=True))
        r2=await service.evaluate_reference(self.db,target,self.space)
        self.assertNotEqual(r2['evaluation_id'],r['evaluation_id'])
        self.assertEqual(target.risk_assess_result,original)
        self.assertEqual((await self.db.execute(select(func.count()).select_from(OperatingEvaluation))).scalar(),2)

    async def test_problem_correction_does_not_cancel_existing_issue(self):
        e,c,_=await self.event();issue=EventLiveIssue(event_id=e.id,reporter_user_id=self.proposer.id,category='ETC',title='fixture',description='fixture')
        self.db.add(issue);await self.db.flush()
        problem={'issue_id':issue.id,'type':'SAFETY','reason':'confirmed incident','evidence':[{'type':'CHECKOUT','id':c.id}]}
        await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c,outcome='PROBLEM',reason='confirmed',problems=[problem]))
        await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c,expected_revision=1,correction_reason='outcome correction'))
        effective=(await service.case_rows(self.db,self.space.id))[0].facts
        self.assertEqual(effective['outcome'],'PROBLEM')
        self.assertEqual(issue.status,'NEW')
        target,_,_=await self.event(-2)
        r=await service.evaluate_reference(self.db,target,self.space)
        self.assertEqual(r['status'],'HOLD')

    async def test_serious_issue_blocks_relaxation_until_separate_completion(self):
        from app.schemas.operating_history import SeriousIssueRequest
        events=await self.seed();e,c,_=events[0]
        issue=EventLiveIssue(event_id=e.id,reporter_user_id=self.proposer.id,category='ETC',title='fixture',description='fixture')
        self.db.add(issue);await self.db.flush()
        req=SeriousIssueRequest(expected_version=0,category='FIRE',reason='confirmed',evidence=[{'type':'CHECKOUT','id':c.id}])
        await service.confirm_serious_issue(self.db,self.space,e,issue,self.owner.id,req)
        p=(await service.refresh_proposals(self.db,self.space,self.rule))[0]
        self.assertIn('UNRESOLVED_SERIOUS_ISSUE',p.items[0]['validation_errors'])
        issue.status='RESOLVED';await self.db.flush()
        self.assertIn(issue.id,await service.unresolved_serious_issues(self.db,self.space.id))
        req.expected_version=1;req.remediation_completed=True
        await service.confirm_serious_issue(self.db,self.space,e,issue,self.owner.id,req)
        self.assertEqual(await service.unresolved_serious_issues(self.db,self.space.id),[])

    async def test_food_migration_idempotent_preserves_submitted_rules_and_verification(self):
        self.rule.admin_rules={**self.rule.admin_rules,'food_policy_code':'LIGHT_SNACKS_ALLOWED','food_policy':'간단한 다과 허용'}
        e,_,_=await self.event();before=deepcopy(e.submitted_rule_snapshot)
        status=self.space.status
        first=await service.transition_food_policy(self.db);second=await service.transition_food_policy(self.db)
        self.assertEqual(first['spaces_changed'],1);self.assertEqual(second['spaces_changed'],0)
        self.assertEqual(self.rule.admin_rules['food_policy_code'],'MEALS_ALLOWED')
        self.assertEqual(e.submitted_rule_snapshot,before);self.assertEqual(self.space.status,status)
        notices=(await self.db.execute(select(OperatingFoodNotice))).scalars().all()
        self.assertEqual(len(notices),1)
        res=await self.client.post(f'/api/spaces/{self.space.id}/food-policy-notice/ack',headers=self.headers(self.owner))
        self.assertEqual(res.status_code,200)
        res=await self.client.get(f'/api/spaces/{self.space.id}/food-policy-notice',headers=self.headers(self.owner))
        self.assertFalse(res.json()['show_notice'])

    async def test_retention_purges_facts_and_evaluations_without_touching_sources(self):
        e,c,r=await self.event();await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c))
        target,_,_=await self.event(-2);await service.evaluate_reference(self.db,target,self.space)
        for model in [OperatingCase,OperatingCaseRevision,OperatingEvaluation]:
            for row in (await self.db.execute(select(model))).scalars(): row.expires_at=service.now()-timedelta(seconds=1)
        await self.db.flush();deleted=await service.purge_expired(self.db)
        self.assertEqual(deleted['operating_cases'],1);self.assertEqual(deleted['operating_evaluations'],1)
        self.assertIsNotNone(await self.db.get(EventReview,r.id));self.assertIsNotNone(await self.db.get(EventAttendanceLog,c.id))
        self.assertIsNotNone(e.submitted_rule_snapshot)

    async def test_api_auth_private_result_and_applicant_score_summary(self):
        await self.seed();e,_,_=await self.event(-2)
        result=await self.client.get(f'/api/events/{e.id}/operating-reference')
        self.assertEqual(result.status_code,401)
        result=await self.client.get(f'/api/events/{e.id}/operating-reference',headers=self.headers(self.other))
        self.assertEqual(result.status_code,403)
        result=await self.client.get(f'/api/events/{e.id}/operating-reference',headers=self.headers(self.proposer))
        self.assertEqual(result.status_code,200);self.assertEqual(result.json()['cases'],[])
        self.assertEqual(result.headers['cache-control'],'no-store')
        result=await self.client.get(f'/api/events/{e.id}/operating-result',headers=self.headers(self.proposer))
        self.assertEqual(result.status_code,403)

    async def test_api_decision_returns_saved_values_and_idempotent_result(self):
        p=await self.ready();req=self.decision(p,selected=[{'item_id':'max_capacity:RELAX','value':12}],comment='owner edit')
        url=f'/api/spaces/{self.space.id}/rule-change/proposals/{p.proposal_id}/decision'
        one=await self.client.post(url,json=req.model_dump(mode='json'),headers=self.headers(self.owner))
        self.assertEqual(one.status_code,200,one.text);self.assertEqual(one.json()['actual_applied_values'],{'max_capacity':12})
        two=await self.client.post(url,json=req.model_dump(mode='json'),headers=self.headers(self.owner))
        self.assertEqual(two.json(),one.json())

    async def test_no_new_opinions_after_decision_means_no_new_candidate(self):
        p=await self.ready();req=self.decision(p,decision='KEEP',comment='current conditions remain appropriate')
        await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        proposals=await service.refresh_proposals(self.db,self.space,self.rule)
        self.assertEqual(len(proposals),1);self.assertEqual(proposals[0].status,'CLOSED')

    async def test_repeated_reviews_one_event_and_one_source_are_not_two(self):
        [(e,c,r)]=await self.seed(count=1)
        additional=EventReview(event_id=e.id,user_id=self.other.id,overall_experience_rating=4,space_suitability='good_fit')
        self.db.add(additional);await self.db.flush()
        case=(await self.db.execute(select(OperatingCase).where(OperatingCase.event_id==e.id))).scalar_one()
        facts=deepcopy(case.facts)
        facts['opinions'].append({'field':'max_capacity','direction':'RELAX','source':{'type':'REVIEW','id':additional.id}})
        case.facts=facts
        p=(await service.refresh_proposals(self.db,self.space,self.rule))[0]
        errors=p.items[0]['validation_errors']
        self.assertEqual(p.items[0]['evidence']['opinion_event_count'],1)
        self.assertIn('MORE_DISTINCT_OPINION_EVENTS_REQUIRED',errors);self.assertNotIn('TWO_SOURCE_TYPES_REQUIRED',errors)
        self.assertIn('FIVE_COMPARABLE_OPERATIONS_REQUIRED',errors)


    async def test_tightening_needs_two_events_not_five_operations(self):
        for index in range(2):
            e,c,r=await self.event(index+1)
            source={'type':'REVIEW','id':r.id}
            await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c,source,direction='TIGHTEN'))
        p=(await service.refresh_proposals(self.db,self.space,self.rule))[0]
        item=next(i for i in p.items if i['direction']=='TIGHTEN')
        self.assertEqual(item['status'],'READY')
        self.assertEqual(item['evidence']['comparable_operation_count'],2)

    async def test_alcohol_four_opinions_separate_from_five_operations(self):
        events=await self.seed(fields=('alcohol_policy_code',))
        for index,(e,c,r) in enumerate(events):
            e.alcohol_policy='제한적 음주';service.record_approved_conditions(e)
            req=self.request(e,c,{'type':'REVIEW','id':r.id},fields=('alcohol_policy_code',),expected_revision=1,correction_reason='confirmed approved limited alcohol')
            if index>=3: req.opinions=[]
            await service.save_case(self.db,e,self.space,self.owner.id,req)
        p=(await service.refresh_proposals(self.db,self.space,self.rule))[0]
        item=next(i for i in p.items if i['field_key']=='alcohol_policy_code')
        self.assertEqual(item['evidence']['comparable_operation_count'],5)
        self.assertEqual(item['evidence']['opinion_event_count'],3)
        self.assertIn('MORE_DISTINCT_OPINION_EVENTS_REQUIRED',item['validation_errors'])
        e,c,r=events[3]
        await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c,{'type':'REVIEW','id':r.id},fields=('alcohol_policy_code',),expected_revision=2,correction_reason='fourth distinct event opinion confirmed'))
        p=(await service.refresh_proposals(self.db,self.space,self.rule))[0]
        self.assertEqual(next(i for i in p.items if i['field_key']=='alcohol_policy_code')['status'],'READY')

    async def test_latest_five_do_not_refill_insufficient_case(self):
        events=await self.seed(count=6)
        e,c,_=events[0]
        await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c,expected_revision=1,outcome='INSUFFICIENT',reason='remaining evidence missing',correction_reason='insufficient confirmation'))
        target,_,_=await self.event(-1)
        result=await service.evaluate_reference(self.db,target,self.space)
        self.assertEqual(result['counts']['selected'],5)
        self.assertEqual(result['counts']['normal'],4)
        self.assertEqual(result['counts']['insufficient'],1)
        self.assertTrue(any(row['reason']=='OUTSIDE_LATEST_FIVE' for row in result['cases']))

    async def test_baseline_change_rechecks_without_resetting_five_operations(self):
        from app.routes.spaces import _record_versioned_rule_change,_rule_set_snapshot
        p=await self.ready();req=self.decision(p)
        snapshot=_rule_set_snapshot(self.rule)
        await _record_versioned_rule_change(self.db,rule_set=self.rule,change_type='OWNER_EDIT',before_snapshot=snapshot,after_snapshot={**snapshot,'outcome_description':'new wording'},created_by_user_id=self.owner.id)
        await service.refresh_proposals(self.db,self.space,self.rule)
        self.assertEqual(p.items[0]['status'],'NEEDS_REVIEW')
        with self.assertRaises(HTTPException) as error: await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        self.assertEqual(error.exception.detail['code'],'OPERATING_BASELINE_CHANGED')
        await service.refresh_proposals(self.db,self.space,self.rule,rebase_id=p.proposal_id)
        self.assertEqual(p.items[0]['status'],'READY')
        self.assertEqual(p.items[0]['evidence']['comparable_operation_count'],5)

    async def test_copy_of_review_checkout_is_not_a_second_source_type(self):
        events=await self.seed()
        for _,checkout,_ in events: checkout.source='REVIEW_SUBMISSION'
        await self.db.flush()
        p=(await service.refresh_proposals(self.db,self.space,self.rule))[0]
        self.assertEqual(p.items[0]['evidence']['source_types'],['REVIEW'])
        self.assertNotIn('TWO_SOURCE_TYPES_REQUIRED',p.items[0]['validation_errors'])
        self.assertEqual(p.items[0]['status'],'READY')

    async def test_two_review_events_suffice_for_opinion_but_not_five_operations(self):
        await self.seed(count=2)
        p=(await service.refresh_proposals(self.db,self.space,self.rule))[0]
        item=p.items[0]
        self.assertEqual(item['evidence']['opinion_event_count'],2)
        self.assertNotIn('MORE_DISTINCT_OPINION_EVENTS_REQUIRED',item['validation_errors'])
        self.assertNotIn('TWO_SOURCE_TYPES_REQUIRED',item['validation_errors'])
        self.assertIn('FIVE_COMPARABLE_OPERATIONS_REQUIRED',item['validation_errors'])

    async def test_checkout_and_issue_opinions_do_not_count_but_operations_remain(self):
        events=await self.seed()
        for index,(e,c,r) in enumerate(events):
            case=(await self.db.execute(select(OperatingCase).where(OperatingCase.event_id==e.id))).scalar_one()
            facts=deepcopy(case.facts)
            if index>0:
                facts['opinions']=[{'field':'max_capacity','direction':'RELAX','source':{'type':'CHECKOUT' if index%2 else 'ISSUE','id':c.id}}]
            case.facts=facts
        p=(await service.refresh_proposals(self.db,self.space,self.rule))[0]
        item=p.items[0]
        self.assertEqual(item['evidence']['comparable_operation_count'],5)
        self.assertEqual(item['evidence']['opinion_event_count'],1)
        self.assertEqual(item['evidence']['source_types'],['REVIEW'])
        self.assertIn('MORE_DISTINCT_OPINION_EVENTS_REQUIRED',item['validation_errors'])

    async def test_deleted_and_other_event_reviews_cannot_supply_opinion(self):
        events=await self.seed()
        for index,(e,c,r) in enumerate(events):
            if index>1:r.deleted_at=service.now()
        first=(await self.db.execute(select(OperatingCase).where(OperatingCase.event_id==events[0][0].id))).scalar_one()
        facts=deepcopy(first.facts);facts['opinions'][0]['source']['id']=events[1][2].id;first.facts=facts
        p=(await service.refresh_proposals(self.db,self.space,self.rule))[0]
        item=p.items[0]
        self.assertEqual(item['evidence']['opinion_event_count'],1)
        self.assertEqual(item['evidence']['comparable_operation_count'],5)

    async def test_original_deletion_keeps_facts_but_reconfirmation_excludes(self):
        events=await self.seed();target,_,_=await self.event(-1)
        before=await service.evaluate_reference(self.db,target,self.space)
        e,c,review=events[0];review.deleted_at=service.now();await self.db.flush()
        after=await service.evaluate_reference(self.db,target,self.space)
        self.assertEqual(before['counts'],after['counts'])
        await service.save_case(self.db,e,self.space,self.owner.id,self.request(e,c,source={'type':'CHECKOUT','id':c.id},expected_revision=1,correction_reason='reconfirmation required',needs_reconfirmation=True))
        result=await service.evaluate_reference(self.db,target,self.space)
        self.assertTrue(any(case['reason']=='EVIDENCE_RECONFIRMATION_REQUIRED' for case in result['cases']))

    async def test_historical_missing_rules_are_not_inferred_from_current_space(self):
        e,_,_=await self.event();e.submitted_rule_snapshot=None;e.created_at=service.now()-timedelta(days=365)
        await service.freeze_submission(self.db,e,self.space,historical=True)
        self.assertFalse(e.submitted_rule_snapshot['verified'])
        with self.assertRaises(HTTPException): service.frozen_policy_space(e,self.space)

    async def test_legacy_label_transition_and_ban_update_compatibility(self):
        from app.schemas.spaces import SpaceRuleSetCreateRequest
        self.rule.admin_rules={**self.rule.admin_rules,'food_policy':'간단한 다과 허용'}
        self.rule.admin_rules.pop('food_policy_code')
        await self.db.flush()
        first=await service.transition_food_policy(self.db)
        self.assertEqual(first['spaces_changed'],1)
        self.assertEqual(self.rule.admin_rules['food_policy_code'],'MEALS_ALLOWED')
        request=SpaceRuleSetCreateRequest(admin_rules={'food_policy':'반입 금지'})
        merged=space_routes._merge_rule_payload(request,self.rule.admin_rules)
        self.assertEqual(merged['food_policy_code'],'NO_FOOD_DRINK')
        self.assertEqual(merged['food_policy'],'반입 금지')
        legacy=SpaceRuleSetCreateRequest(admin_rules={'food_policy_code':'LIGHT_SNACKS_ALLOWED'})
        self.assertEqual(legacy.admin_rules.food_policy_code,'MEALS_ALLOWED')
        self.assertEqual(service.policy_code({'food_policy':'custom uncertain restriction'},'food'),None)

    async def test_frozen_food_rule_does_not_auto_pass_cooking(self):
        from app.services.event_policy_check_service import evaluate_event_policy_checks
        e,_,_=await self.event();self.rule.admin_rules={**self.rule.admin_rules,'food_policy_code':'MEALS_ALLOWED','food_policy':service.FOOD_LABEL}
        e.submitted_rule_snapshot=None;await service.freeze_submission(self.db,e,self.space)
        payload={'activity_date':e.activity_date,'start_time':'09:00','end_time':'10:00','expected_participants':5,'food_policy':'음식 조리','alcohol_policy':'없음','categories':['워크숍'],'equipment_types':[]}
        result=evaluate_event_policy_checks(service.frozen_policy_space(e,self.space),payload)
        self.assertNotEqual(result['review_result']['status'],'AUTO_PASS')
        self.rule.admin_rules={**self.rule.admin_rules,'food_policy_code':'NO_FOOD_DRINK','max_capacity':4,'operation_hours':'12:00-14:00'}
        frozen=service.frozen_policy_space(e,self.space)
        self.assertEqual(frozen.space_rule_sets[0].admin_rules['food_policy_code'],'MEALS_ALLOWED')
        self.assertEqual(frozen.max_capacity,10)

    async def test_outbox_retries_without_duplicate_notification_and_requires_ai_ack(self):
        source,p=await self.apind_review();req=self.decision(p)
        result=await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        notify=AsyncMock(return_value=SimpleNamespace(id=1))
        callback=AsyncMock(return_value=(200,{'success':True}))
        with patch('app.services.push_notification_service.enqueue_push_notification',notify), patch('app.services.api_and_d_client.submit_rule_change_signal',AsyncMock(return_value=(200,{'success':True}))), patch('app.services.api_and_d_client.send_rule_change_decision',callback), patch('app.services.space_sync_service.sync_space_to_apind',AsyncMock(return_value={'success':True})):
            await service.process_outbox(self.db,limit=30)
            row=(await self.db.execute(select(OperatingOutbox).where(OperatingOutbox.action_key==f'decision:{self.space.id}:{self.owner.id}:{req.request_id}'))).scalar_one()
            self.assertEqual(row.last_error,'AI_DECISION_ACK_REQUIRED')
            calls=notify.await_count
            from sqlalchemy import update
            await self.db.execute(update(OperatingOutbox).where(OperatingOutbox.id==row.id).values(updated_at=service.now()-timedelta(minutes=6)))
            await self.db.commit()
            callback.return_value=(200,{'success':True,'proposal_id':source.apind_proposal_id,'proposal_complete':True,'request_id':str(req.request_id),'selected_items':result['selected_items'],'actual_applied_values':result['actual_applied_values']})
            await service.process_outbox(self.db,limit=30)
            self.assertEqual(row.status,'SYNCED');self.assertEqual(notify.await_count,calls)
            payload=callback.call_args.kwargs
            self.assertEqual(payload['actual_applied_values'],{'max_capacity':11})
            self.assertEqual(callback.call_args.args[0],source.apind_proposal_id)
            self.assertEqual(payload['dml_proposal_id'],p.proposal_id)
            self.assertEqual(payload['source_items'],[{'item_id':'max_capacity:RELAX','change_index':0,'field_key':'max_capacity'}])

    async def test_evidence_needed_proposal_notifies_once_without_allowing_apply(self):
        from app.models.push_notifications import PushNotification
        await self.seed(count=1)
        proposals=await service.refresh_proposals(self.db,self.space,self.rule)
        p=next(p for p in proposals if p.status=='OPEN')
        self.assertTrue(all(i['status']=='EVIDENCE_NEEDED' and not i['applicable'] for i in p.items))
        await service.refresh_proposals(self.db,self.space,self.rule)
        jobs=(await self.db.execute(select(OperatingOutbox).where(OperatingOutbox.action_key=='proposal:'+p.proposal_id))).scalars().all()
        self.assertEqual(len(jobs),1)
        with patch('app.services.api_and_d_client.submit_rule_change_signal',AsyncMock(return_value=(200,{'success':True}))):
            await service.process_outbox(self.db,limit=30)
            await service.process_outbox(self.db,limit=30)
        self.assertEqual((await self.db.execute(select(func.count()).select_from(PushNotification))).scalar_one(),1)
        with self.assertRaises(HTTPException) as err:
            await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,self.decision(p))
        self.assertEqual(err.exception.detail['code'],'OPERATING_SELECTION_INVALID')

    async def test_apind_arrival_notifies_once_before_evidence_ready_and_skips_withdrawn(self):
        from app.models.push_notifications import PushNotification
        from app.services.rule_change_apind_service import _enqueue_rule_change_proposal_notification
        source,review=await self.apind_review(seed=False)
        self.assertFalse(any(i['status']=='READY' for i in review.items))
        for _ in range(2):
            await _enqueue_rule_change_proposal_notification(self.db,space=self.space,proposal=source)
        rows=(await self.db.execute(select(PushNotification))).scalars().all()
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0].action_code,'RULE_CHANGE_PROPOSAL_CREATED')
        self.assertTrue(rows[0].target_endpoint.endswith('/'+source.dml_proposal_id))
        source.decision_status='withdrawn';source.apind_proposal_id='rcp_withdrawn_fixture'
        await _enqueue_rule_change_proposal_notification(self.db,space=self.space,proposal=source)
        self.assertEqual((await self.db.execute(select(func.count()).select_from(PushNotification))).scalar_one(),1)

    async def test_dispatch_persists_invalid_token_cleanup_and_partial_failure(self):
        from app.models.user_push_tokens import UserPushToken
        from app.services.push_notification_service import enqueue_push_notification,dispatch_pending_push_notifications
        bad=UserPushToken(user_id=self.owner.id,fcm_token='invalid-fixture-token',platform='ANDROID',is_active=True)
        good=UserPushToken(user_id=self.owner.id,fcm_token='valid-fixture-token',platform='ANDROID',is_active=True)
        self.db.add_all([bad,good]);await self.db.flush()
        n=await enqueue_push_notification(self.db,user_id=self.owner.id,notification_type='SYSTEM_NOTICE',title='fixture',body='fixture')
        def response(**kwargs):
            return {'success':True,'reason':'FCM_PARTIAL_FAILURE','success_count':1,'failure_count':1,
                'token_results':[{'index':i,'success':t.startswith('valid-'),
                    'error_code':None if t.startswith('valid-') else 'UNREGISTERED'} for i,t in enumerate(kwargs['tokens'])]}
        with patch('app.services.fcm_service.send_multicast_notification',side_effect=response):
            self.assertEqual(await dispatch_pending_push_notifications(self.db),1)
        states=dict((await self.db.execute(select(UserPushToken.id,UserPushToken.is_active))).all())
        self.assertFalse(states[bad.id]);self.assertTrue(states[good.id])
        self.assertEqual(n.delivery_status,'SENT')
        self.assertEqual(json.loads(n.last_error)['failed_tokens'],[{'token_id':bad.id,'code':'UNREGISTERED'}])

    async def test_dispatch_does_not_disable_a_replacement_registration(self):
        from app.models.user_push_tokens import UserPushToken
        from app.services.push_notification_service import enqueue_push_notification,dispatch_pending_push_notifications
        token=UserPushToken(user_id=self.owner.id,fcm_token='old-fixture-token',platform='ANDROID',is_active=True)
        self.db.add(token);await self.db.flush()
        await enqueue_push_notification(self.db,user_id=self.owner.id,notification_type='SYSTEM_NOTICE',title='fixture',body='fixture')
        def response(**kwargs):
            token.fcm_token='replacement-fixture-token'
            return {'success':False,'reason':'UNREGISTERED','failure_count':1,
                'token_results':[{'index':0,'success':False,'error_code':'UNREGISTERED'}]}
        with patch('app.services.fcm_service.send_multicast_notification',side_effect=response):
            await dispatch_pending_push_notifications(self.db)
        active=(await self.db.execute(select(UserPushToken.is_active).where(UserPushToken.id==token.id))).scalar_one()
        self.assertTrue(active)

    async def test_apind_alias_api_preserves_exact_source_and_partial_decision(self):
        source,p=await self.apind_review(changes=[{'field_key':'max_capacity','proposed_value':12},{'field_key':'food_policy_code','proposed_value':'MEALS_ALLOWED'}])
        detail=await self.client.get(f'/api/spaces/{self.space.id}/rule-change/proposals/{source.dml_proposal_id}',headers=self.headers(self.owner))
        self.assertEqual(detail.status_code,200)
        self.assertEqual(detail.json()['proposal']['apind_proposal_id'],source.apind_proposal_id)
        req=self.decision(p,selected=[{'item_id':'max_capacity:RELAX','value':12}])
        url=f'/api/spaces/{self.space.id}/rule-change/proposals/{source.dml_proposal_id}/decision'
        first=await self.client.post(url,headers=self.headers(self.owner),json=req.model_dump(mode='json'))
        self.assertEqual(first.status_code,200);self.assertEqual(first.json()['apind_proposal_id'],source.apind_proposal_id)
        self.assertEqual(first.json()['actual_applied_values'],{'max_capacity':12})
        self.assertEqual(source.decision_status,'pending');self.assertEqual(self.rule.admin_rules['food_policy_code'],'NO_FOOD_DRINK')
        again=await self.client.post(url,headers=self.headers(self.owner),json=req.model_dump(mode='json'))
        self.assertEqual(first.json(),again.json())
        row=(await self.db.execute(select(OperatingOutbox).where(OperatingOutbox.action_key==f'decision:{self.space.id}:{self.owner.id}:{req.request_id}'))).scalar_one()
        self.assertFalse(row.payload['proposal_complete']);self.assertEqual(row.payload['apind_proposal_id'],source.apind_proposal_id)

    async def test_independent_proposal_skips_external_decision_including_legacy_queue(self):
        p=await self.ready();req=self.decision(p)
        result=await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        self.assertEqual(result['callback_status'],'SKIPPED_NO_APIND_PROPOSAL')
        callback=AsyncMock()
        with patch('app.services.push_notification_service.enqueue_push_notification',AsyncMock()), patch('app.services.api_and_d_client.submit_rule_change_signal',AsyncMock(return_value=(200,{}))), patch('app.services.api_and_d_client.send_rule_change_decision',callback), patch('app.services.space_sync_service.sync_space_to_apind',AsyncMock(return_value={'success':True})):
            row=(await self.db.execute(select(OperatingOutbox).where(OperatingOutbox.action_key==f'decision:{self.space.id}:{self.owner.id}:{req.request_id}'))).scalar_one()
            row.payload={k:v for k,v in row.payload.items() if k not in {'apind_proposal_id','proposal_complete'}}
            await service.process_outbox(self.db,limit=30)
        callback.assert_not_awaited();self.assertEqual(row.status,'SYNCED')
        self.assertEqual(row.payload['callback_skipped_reason'],'NO_APIND_SOURCE')

    async def test_partial_callbacks_are_ordered_and_stale_current_cannot_reopen(self):
        source,p=await self.apind_review(changes=[{'field_key':'max_capacity','proposed_value':11},{'field_key':'food_policy_code','proposed_value':'MEALS_ALLOWED'}])
        keep=self.decision(p,selected=[{'item_id':'food_policy_code:RELAX'}],decision='KEEP',comment='keep current food policy')
        await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,keep)
        self.assertEqual(source.decision_status,'pending')
        from app.services.rule_change_apind_service import _upsert_current_items
        await _upsert_current_items(self.db,space=self.space,response_body={'items':[{'proposal_id':source.apind_proposal_id,
            'proposed_changes':[source.proposed_changes[0]]}]})
        self.assertEqual(len(source.proposed_changes),2)
        _,_,p,_=await service.get_apind_review(self.db,self.space.id,source.apind_proposal_id,self.owner.id)
        apply=self.decision(p)
        await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,apply)
        self.assertEqual(source.decision_status,'applied')
        await _upsert_current_items(self.db,space=self.space,response_body={'items':[{'proposal_id':source.apind_proposal_id,'proposed_changes':source.proposed_changes}]})
        self.assertEqual(source.decision_status,'applied')
        async def ack(origin,decision,**body):return 200,{'proposal_id':origin,**body}
        callback=AsyncMock(side_effect=[(500,{}),None])
        with patch('app.services.push_notification_service.enqueue_push_notification',AsyncMock()), patch('app.services.api_and_d_client.submit_rule_change_signal',AsyncMock(return_value=(200,{}))), patch('app.services.api_and_d_client.send_rule_change_decision',callback), patch('app.services.space_sync_service.sync_space_to_apind',AsyncMock(return_value={'success':True})):
            await service.process_outbox(self.db,limit=30)
            self.assertEqual(callback.await_count,1)
            from sqlalchemy import update
            await self.db.execute(update(OperatingOutbox).where(OperatingOutbox.payload['apind_proposal_id'].astext==source.apind_proposal_id,OperatingOutbox.status=='FAILED').values(updated_at=service.now()-timedelta(minutes=6)))
            await self.db.commit();callback.side_effect=ack
            await service.process_outbox(self.db,limit=30)
        self.assertEqual([c.kwargs['proposal_complete'] for c in callback.call_args_list],[False,False,True])
        self.assertEqual(source.callback_status,'SYNCED')

    async def test_local_and_apind_capacity_ready_without_independent_capacity_limit(self):
        source, proposal = await self.apind_review()
        for limit in (None, 10):
            with self.subTest(limit=limit):
                self.space.space_infos = {'operating_limits': {} if limit is None else {'max_capacity': limit}}
                await self.db.flush()
                _, _, proposal, detail = await service.get_apind_review(
                    self.db, self.space.id, source.apind_proposal_id, self.owner.id)
                item = next(i for i in detail.model_dump()['comparison'] if i['item_id'] == 'max_capacity:RELAX')
                self.assertEqual(len(item['evidence']['direct_event_ids']), 5)
                self.assertEqual(item['validation_errors'], [])
                self.assertEqual(item['status'], 'READY')
                self.assertTrue(detail.can_apply)
                local = next(p for p in await service.refresh_proposals(self.db, self.space, self.rule)
                             if not p.apind_proposal_id and p.status == 'OPEN')
                local_item = next(i for i in local.items if i['item_id'] == 'max_capacity:RELAX')
                self.assertEqual(local_item['status'], 'READY')
                self.assertEqual(local_item['validation_errors'], [])
                self.assertEqual(self.rule.admin_rules['max_capacity'], 10)
        # A value beyond final-approved and actual headcount still cannot be applied.
        with self.assertRaises(HTTPException) as caught:
            await service.decide_proposal(self.db, self.space.id, proposal.proposal_id,
                self.owner.id, self.decision(proposal, selected=[{'item_id': 'max_capacity:RELAX', 'value': 15}],
                                            comment='synthetic edited value'))
        self.assertEqual(caught.exception.detail['code'], 'OPERATING_SELECTION_INVALID')
        self.assertIn('DIRECT_ITEM_EVIDENCE_REQUIRED_FOR_EDITED_VALUE', str(caught.exception.detail))
        self.assertEqual(self.rule.admin_rules['max_capacity'], 10)
        request = self.decision(proposal)
        result = await service.decide_proposal(self.db, self.space.id, proposal.proposal_id, self.owner.id, request)
        self.assertEqual(result['actual_applied_values'], {'max_capacity': 11})
        self.assertEqual(self.rule.admin_rules['food_policy_code'], 'NO_FOOD_DRINK')
        self.assertEqual(await service.decide_proposal(self.db, self.space.id, proposal.proposal_id,
                                                     self.owner.id, request), result)

    async def test_apind_source_change_and_withdrawal_fail_closed(self):
        source,p=await self.apind_review(changes=[{'field_key':'max_capacity','proposed_value':11},{'field_key':'food_policy_code','proposed_value':'MEALS_ALLOWED'}])
        req=self.decision(p,selected=[{'item_id':'food_policy_code:RELAX'}],decision='KEEP',comment='decline food change')
        await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        source.proposed_changes=[{'field_key':'max_capacity','proposed_value':12},{'field_key':'food_policy_code','proposed_value':'MEALS_ALLOWED'}]
        await self.db.flush();_,_,p,_=await service.get_apind_review(self.db,self.space.id,source.apind_proposal_id,self.owner.id)
        with self.assertRaises(HTTPException) as caught:await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,self.decision(p))
        self.assertEqual(caught.exception.detail['code'],'OPERATING_APIND_SOURCE_CHANGED')
        source.decision_status='withdrawn';await self.db.flush()
        with self.assertRaises(HTTPException) as caught:await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,self.decision(p))
        self.assertEqual(caught.exception.detail['code'],'OPERATING_APIND_SOURCE_WITHDRAWN')
        self.assertEqual(self.rule.admin_rules['max_capacity'],10)

    async def test_apind_original_id_guard_and_cross_space_source(self):
        from app.services import api_and_d_client
        with patch.object(api_and_d_client,'_request',AsyncMock(return_value=(200,{}))) as request:
            for value in ['operating-fixture','apind-fixture','deliberation-1','']:
                with self.assertRaises(ValueError):await api_and_d_client.send_rule_change_decision(value,'APPLY')
            request.assert_not_awaited()
            await api_and_d_client.send_rule_change_decision('rcp_fixture','KEEP')
            self.assertEqual(request.call_args.kwargs['json'],{'proposal_id':'rcp_fixture','decision':'KEEP'})
        source,p=await self.apind_review()
        with self.assertRaises(HTTPException):await service.get_apind_review(self.db,self.space.id+999,source.apind_proposal_id,self.owner.id)
        with self.assertRaises(HTTPException):await service.get_apind_review(self.db,self.space.id,source.apind_proposal_id,self.other.id)

    async def test_extended_decision_waits_for_confirmed_apind_contract(self):
        from app.services import api_and_d_client
        body={'dml_proposal_id':'operating-fixture','request_id':str(uuid4()),'selected_items':['max_capacity:RELAX'],
            'source_items':[{'item_id':'max_capacity:RELAX','change_index':0,'field_key':'max_capacity'}],
            'actual_applied_values':{'max_capacity':12},'proposal_complete':False}
        with patch.object(api_and_d_client,'_request',AsyncMock(return_value=(200,{}))) as request:
            with patch.object(api_and_d_client,'OPERATING_DECISION_CONTRACT_ENABLED',False):
                with self.assertRaisesRegex(RuntimeError,'AI_DECISION_CONTRACT_NOT_CONFIRMED'):
                    await api_and_d_client.send_rule_change_decision('rcp_fixture','APPLY',**body)
            request.assert_not_awaited()
            with patch.object(api_and_d_client,'OPERATING_DECISION_CONTRACT_ENABLED',True):
                await api_and_d_client.send_rule_change_decision('rcp_fixture','APPLY',**body)
            self.assertEqual(request.call_args.kwargs['json'],{'proposal_id':'rcp_fixture','decision':'APPLY',**body})

    async def test_final_keep_preserves_prior_applied_proposal_status(self):
        source,p=await self.apind_review(changes=[{'field_key':'max_capacity','proposed_value':11},{'field_key':'food_policy_code','proposed_value':'MEALS_ALLOWED'}])
        await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,self.decision(p))
        _,_,p,_=await service.get_apind_review(self.db,self.space.id,source.apind_proposal_id,self.owner.id,rebase=True)
        result=await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,
            self.decision(p,selected=[{'item_id':'food_policy_code:RELAX'}],decision='KEEP',comment='keep food setting'))
        self.assertEqual(result['proposal']['status'],'applied')
        self.assertEqual(source.decision_status,'applied')
        self.assertEqual(p.status,'CLOSED')

    async def test_apind_ids_are_not_guessed_from_similar_changes(self):
        first,a=await self.apind_review()
        second,b=await self.apind_review(seed=False)
        self.assertNotEqual(a.proposal_id,b.proposal_id)
        self.assertEqual(a.apind_proposal_id,first.apind_proposal_id)
        self.assertEqual(b.apind_proposal_id,second.apind_proposal_id)
        await service.decide_proposal(self.db,self.space.id,a.proposal_id,self.owner.id,self.decision(a))
        self.assertEqual(first.decision_status,'applied');self.assertEqual(second.decision_status,'pending')

    async def test_apind_tightening_stays_closed_after_refresh(self):
        for index in range(2):
            e,c,r=await self.event(index+1)
            req=self.request(e,c,{'type':'REVIEW','id':r.id} if index else None,direction='TIGHTEN')
            await service.save_case(self.db,e,self.space,self.owner.id,req)
        source,p=await self.apind_review(seed=False,changes=[{'field_key':'max_capacity','proposed_value':8}])
        req=self.decision(p,selected=[{'item_id':'max_capacity:TIGHTEN'}])
        await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,req)
        _,_,p,_=await service.get_apind_review(self.db,self.space.id,source.apind_proposal_id,self.owner.id)
        self.assertEqual(p.status,'CLOSED');self.assertEqual(len(p.items),1)
        self.assertEqual(p.items[0]['item_id'],'max_capacity:TIGHTEN')

    async def test_apind_source_migration_is_additive_and_repeatable(self):
        import importlib.util
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        await self.db.execute(text('ALTER TABLE operating_rule_proposals DROP COLUMN apind_proposal_id'))
        await self.db.execute(text("INSERT INTO operating_rule_proposals(proposal_id,space_id,group_key,baseline_revision_id,status,items,evidence_version) VALUES('pre-migration-fixture',:s,'legacy-fixture',:r,'OPEN','[]','unchanged')"),{'s':self.space.id,'r':self.initial.id})
        spec=importlib.util.spec_from_file_location('origin_migration','alembic/versions/20261020120000_operating_apind_origin.py')
        migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
        def apply(connection):
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade();migration.upgrade()
        await self.connection.run_sync(apply)
        row=(await self.db.execute(text("SELECT apind_proposal_id,evidence_version FROM operating_rule_proposals WHERE proposal_id='pre-migration-fixture'"))).one()
        self.assertEqual(tuple(row),(None,'unchanged'))

    async def test_apind_unknown_fields_do_not_copy_raw_text_or_apply(self):
        source,p=await self.apind_review(changes=[{'field_key':'private_free_text','proposed_value':'synthetic private source text'}])
        self.assertNotIn('synthetic private source text',json.dumps(p.items))
        self.assertEqual(p.items[0]['status'],'EVIDENCE_NEEDED')
        with self.assertRaises(HTTPException):
            await service.decide_proposal(self.db,self.space.id,p.proposal_id,self.owner.id,
                self.decision(p,selected=[{'item_id':p.items[0]['item_id']}]))

    async def test_draft_sync_is_intentionally_skipped_but_real_failure_retries(self):
        for response,status in [({'success':False,'code':'SPACE_SYNC_SKIPPED'},'SYNCED'),({'success':False,'code':'SPACE_SYNC_FAILED'},'FAILED')]:
            row=OperatingOutbox(action_key='draft-sync-fixture:'+uuid4().hex,payload={'kind':'SPACE_SYNC','space_id':self.space.id})
            self.db.add(row);await self.db.flush()
            with patch('app.services.space_sync_service.sync_space_to_apind',AsyncMock(return_value=response)):
                await service.process_outbox(self.db,limit=1)
            self.assertEqual(row.status,status)
            self.assertEqual(row.last_error,'SPACE_SYNC_FAILED' if status=='FAILED' else None)

    async def test_concurrent_same_request_is_one_commit(self):
        from sqlalchemy import delete
        p=await self.ready();req=self.decision(p)
        space_id,owner_id,proposal_id=self.space.id,self.owner.id,p.proposal_id
        people=[self.owner.id,self.proposer.id,self.other.id]
        events=list((await self.db.execute(select(Event.id).where(Event.space_id==space_id))).scalars())
        rule_id=self.rule.id
        await self.db.commit();await self.transaction.commit()
        async def run():
            async with AsyncSession(self.engine,expire_on_commit=False) as db:
                result=await service.decide_proposal(db,space_id,proposal_id,owner_id,req)
                await db.commit();return result
        try:
            a,b=await asyncio.wait_for(asyncio.gather(run(),run()),timeout=15)
            self.assertEqual(a,b)
            async with AsyncSession(self.engine) as db:
                self.assertEqual((await db.execute(select(func.count()).select_from(OperatingDecision).where(OperatingDecision.space_id==space_id))).scalar(),1)
        finally:
            async with self.engine.begin() as conn:
                for model in [OperatingDecision,OperatingRuleProposal,OperatingFoodNotice]: await conn.execute(delete(model).where(model.space_id==space_id))
                await conn.execute(delete(OperatingOutbox).where(OperatingOutbox.payload['space_id'].as_integer()==space_id))
                for model in [OperatingCaseRevision,OperatingCase,OperatingEvaluation,EventAttendanceLog,EventReview]: await conn.execute(delete(model).where(model.event_id.in_(events)))
                await conn.execute(delete(Event).where(Event.id.in_(events)))
                await conn.execute(delete(SpaceRuleSetHistory).where(SpaceRuleSetHistory.space_rule_set_id==rule_id))
                await conn.execute(delete(SpaceRuleSet).where(SpaceRuleSet.id==rule_id))
                await conn.execute(delete(Space).where(Space.id==space_id))
                await conn.execute(delete(User).where(User.id.in_(people)))


    async def test_actual_result_api_roundtrip_and_retention_deadline(self):
        e,c,_=await self.event();body=self.request(e,c).model_dump(mode='json')
        url=f'/api/events/{e.id}/operating-result'
        result=await self.client.put(url,json=body,headers=self.headers(self.owner))
        self.assertEqual(result.status_code,200,result.text)
        payload=result.json();self.assertEqual(payload['revision'],1)
        self.assertTrue(payload['historical_conditions_verified'])
        self.assertEqual(service.utc(payload['expires_at']),e.activity_end_at+timedelta(days=180))
        result=await self.client.get(url,headers=self.headers(self.owner))
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(len(result.json()['history']),1)
        self.assertNotIn('affected_user_ids',json.dumps(result.json()))

    async def test_adding_historical_snapshot_preserves_application_edit_time(self):
        from sqlalchemy import update
        e,_,_=await self.event()
        await self.db.execute(update(Event).where(Event.id==e.id).values(submitted_rule_snapshot=None,updated_at=datetime(2026,10,1)))
        await self.db.flush()
        await service.transition_food_policy(self.db)
        await self.db.refresh(e)
        self.assertEqual(e.updated_at,datetime(2026,10,1))
        self.assertIsNotNone(e.submitted_rule_snapshot)


    async def test_missing_actual_insufficient_case_reserves_latest_five_slot(self):
        events=await self.seed(count=6)
        e,c,_=events[0]
        req=OperatingCaseRequest(expected_revision=1,outcome='INSUFFICIENT',reason='actual conditions cannot be confirmed',correction_reason='missing actuals')
        await service.save_case(self.db,e,self.space,self.owner.id,req)
        target,_,_=await self.event(-1)
        result=await service.evaluate_reference(self.db,target,self.space)
        self.assertEqual(result['counts']['selected'],5)
        self.assertEqual(result['counts']['normal'],4)
        self.assertEqual(result['counts']['insufficient'],1)
        stored=(await self.db.execute(select(OperatingCase).where(OperatingCase.event_id==e.id))).scalar_one()
        self.assertIsNone(stored.facts['actual'])


    async def patch_pending(self,e,request):
        from app.routes import events
        async def database(): yield self.db
        with patch.object(events,'get_async_db',database), patch.object(events,'assert_transaction_allowed',AsyncMock()), patch.object(events,'assert_relation_allowed',AsyncMock()):
            return await events.patch_event(e.id,request,locale=None,accept_language=None,user_data={'user_id':self.proposer.id},db=self.db)

    async def test_title_only_edit_keeps_old_snapshot_and_score(self):
        from app.schemas.events import EventProposalPatchRequest
        e,_,_=await self.event(-1);e.lifecycle_status='PAYMENT_PENDING';await self.db.flush()
        original=deepcopy(e.submitted_rule_snapshot);risk=deepcopy(e.risk_assess_result)
        self.rule.admin_rules={**self.rule.admin_rules,'food_policy_code':'MEALS_ALLOWED','food_policy':service.FOOD_LABEL};await self.db.flush()
        await self.patch_pending(e,EventProposalPatchRequest(title='title changed'))
        self.assertEqual(e.submitted_rule_snapshot,original);self.assertEqual(e.risk_assess_result,risk)
        self.assertEqual(e.rule_submission_history or [],[])

    async def test_explicit_resubmission_keeps_previous_rule_and_approved_conditions(self):
        from app.schemas.events import EventProposalPatchRequest
        from app.routes.spaces import _record_versioned_rule_change,_rule_set_snapshot
        e,_,_=await self.event(-1);e.lifecycle_status='PAYMENT_PENDING';await self.db.flush()
        original=deepcopy(e.submitted_rule_snapshot);approved=deepcopy(e.approved_operation_conditions)
        before=_rule_set_snapshot(self.rule)
        self.rule.admin_rules={**self.rule.admin_rules,'food_policy_code':'MEALS_ALLOWED','food_policy':service.FOOD_LABEL}
        await _record_versioned_rule_change(self.db,rule_set=self.rule,change_type='SYSTEM_REVIEW',before_snapshot=before,after_snapshot=_rule_set_snapshot(self.rule),created_by_user_id=self.owner.id)
        await self.patch_pending(e,EventProposalPatchRequest(resubmit_with_current_rules=True))
        self.assertEqual(e.rule_submission_history[0]['rule_snapshot'],original)
        self.assertEqual(e.rule_submission_history[0]['approved_conditions'],approved)
        self.assertEqual(e.submitted_rule_snapshot['rule_set']['admin_rules']['food_policy_code'],'MEALS_ALLOWED')
        self.assertNotEqual(e.submitted_rule_snapshot['revision']['revision_id'],original['revision']['revision_id'])


    async def test_freezing_keeps_existing_norms_and_base_score_inputs(self):
        from app.models.norms import Norm,SpaceNorm
        from app.utils.enum_util import NormCategory
        from app.services.risk_score_calculator import calculate_risk
        self.space.space_infos={**self.space.space_infos,'noise_settings':{'allowed_decibel':70},'management_settings':{'manager':'상시 관리'},'operation_schedule':{'daily':'09:00-18:00'},'pricing_settings':{'fee':1000},'safety_info':{'condition':'관리 중'}}
        norm=Norm(category=list(NormCategory)[0],content='음식 금지 fixture '+uuid4().hex[:8],description='fixture',is_active=True)
        self.db.add(norm);await self.db.flush();self.db.add(SpaceNorm(space_id=self.space.id,norm_id=norm.id));await self.db.flush()
        self.space,self.rule=await service.load_space(self.db,self.space.id)
        e,_,_=await self.event(-1)
        frozen=service.frozen_policy_space(e,self.space)
        self.assertEqual(frozen.norms,self.space.norms)
        self.assertEqual(frozen.noise_settings,self.space.noise_settings)
        self.assertEqual(frozen.management_settings,self.space.management_settings)
        payload={'title':'회의','categories':['교육'],'expected_participants':5,'food_policy':'없음','alcohol_policy':'없음','equipment_types':[],'start_time':'09:00','end_time':'10:00'}
        self.assertEqual(calculate_risk(payload,frozen),calculate_risk(payload,self.space))


if __name__=='__main__': unittest.main()
