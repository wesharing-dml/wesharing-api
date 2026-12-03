"""Synthetic event proposal checks; no service DB, users or external calls."""
from contextlib import ExitStack
from copy import deepcopy
import unittest
from unittest.mock import AsyncMock, Mock, patch

import app.main as app_main
from fastapi import HTTPException
from app.models.spaces import Space
from app.routes import events
from app.schemas.events import EventProposalRequest
from app.services import provider_management_service


class EventSnapshotValidationOrderTests(unittest.IsolatedAsyncioTestCase):
    async def propose(self, rules, *, duplicate=None):
        space=Space(id=1,owner_id='u_2',name='synthetic',opening_hours={},weekly_operating_schedule=None)
        db=AsyncMock()
        db.add=Mock()
        db.execute.return_value=Mock(scalar_one_or_none=Mock(return_value=space))
        async def refresh(event):
            event.id=1
        db.refresh.side_effect=refresh
        async def database():
            yield db
        async def freeze(session,event,selected_space):
            event.submitted_rule_snapshot={'verified':True,'rule_set':{'admin_rules':deepcopy(rules)},
                'opening_hours':{},'weekly_operating_schedule':None,'space_policy_context':{},'norms':[]}
        request=EventProposalRequest(space_id=1,title='synthetic',activity_date='2099-01-01',
                                     start_time='09:00',end_time='10:00',expected_participants=1)
        with ExitStack() as stack:
            for name in ['policy_lock','assert_new_reservation_allowed','assert_no_sanction',
                         'assert_counterparties_allowed','assert_relation_allowed']:
                stack.enter_context(patch.object(events,name,new_callable=AsyncMock,create=True))
            stack.enter_context(patch.object(events,'get_async_db',database))
            stack.enter_context(patch.object(events,'booking_contact_snapshot',AsyncMock(return_value={'source':'FIXTURE'}),create=True))
            stack.enter_context(patch.object(events,'_find_recent_duplicate_event',AsyncMock(return_value=duplicate)))
            stack.enter_context(patch.object(events,'event_schedule_availability_code',return_value=None))
            stack.enter_context(patch.object(events,'event_booking_windows',return_value=[]))
            stack.enter_context(patch.object(events.operating_history,'freeze_submission',side_effect=freeze))
            stack.enter_context(patch.object(provider_management_service,'pricing_snapshot',return_value={}))
            stack.enter_context(patch.object(provider_management_service,'assert_paid_reservation_allowed',new_callable=AsyncMock))
            calculate=stack.enter_context(patch.object(events.risk_score_calculator,'calculate_risk',return_value={'risk_score':0}))
            stack.enter_context(patch.object(events,'_apply_policy_check'))
            stack.enter_context(patch.object(events,'_auto_approve_self_owned_light_deliberation_if_needed'))
            stack.enter_context(patch.object(events,'_event_to_response',return_value={'synthetic_success':True}))
            try:
                result=await events.propose_event(request,locale='ko',accept_language=None,user_data={'user_id':1},db=db)
                error=None
            except HTTPException as exc:
                result=None
                error=exc
        return result,error,db,calculate

    async def test_incomplete_specific_period_fails_before_first_commit(self):
        result,error,db,calculate=await self.propose({'operation_period_type':'SPECIFIC','operation_hours':'09:00-18:00'})
        self.assertIsNone(result)
        self.assertEqual(error.detail['code'],'OPERATING_ORIGINAL_SCHEDULE_INVALID')
        db.commit.assert_not_awaited()
        db.add.assert_not_called()
        calculate.assert_not_called()

    async def test_inverted_specific_period_still_rejected_before_commit(self):
        result,error,db,calculate=await self.propose({'operation_period_type':'SPECIFIC','operation_start_date':'2099-02-01',
            'operation_end_date':'2099-01-01','operation_hours':'09:00-18:00'})
        self.assertIsNotNone(error)
        db.commit.assert_not_awaited()
        calculate.assert_not_called()

    async def test_valid_specific_period_keeps_dates_and_success_path(self):
        result,error,db,calculate=await self.propose({'operation_period_type':'SPECIFIC','operation_start_date':'2099-01-01',
            'operation_end_date':'2099-01-31','operation_hours':'09:00-18:00'})
        self.assertIsNone(error)
        self.assertTrue(result['synthetic_success'])
        self.assertEqual(db.commit.await_count,2)
        view=calculate.call_args.args[1]
        self.assertEqual(view.weekly_operating_schedule['period_type'],'SPECIFIC')
        self.assertEqual(view.weekly_operating_schedule['start_date'],'2099-01-01')
        self.assertEqual(view.weekly_operating_schedule['end_date'],'2099-01-31')

    async def test_always_schedule_keeps_existing_all_days_semantics(self):
        result,error,db,calculate=await self.propose({'operation_period_type':'ALWAYS','operation_hours':'09:00-18:00'})
        self.assertIsNone(error)
        self.assertTrue(result['synthetic_success'])
        schedule=calculate.call_args.args[1].weekly_operating_schedule
        self.assertEqual(schedule['period_type'],'ALWAYS')
        self.assertEqual(len(schedule['days']),7)
        self.assertTrue(all(day['enabled'] for day in schedule['days']))

    async def test_existing_duplicate_response_not_rewritten_or_reassessed(self):
        result,error,db,calculate=await self.propose({},duplicate=Mock())
        self.assertIsNone(error)
        self.assertTrue(result['synthetic_success'])
        db.commit.assert_not_awaited()
        calculate.assert_not_called()

    async def test_legacy_specific_labels_without_dates_do_not_commit_or_guess_dates(self):
        for label in ['특정기간','특정 기간','SPECIFIC']:
            with self.subTest(label=label):
                rules={'operation_period':label,'operation_hours':'09:00-18:00'}
                original=deepcopy(rules)
                result,error,db,calculate=await self.propose(rules)
                self.assertIsNotNone(error)
                db.commit.assert_not_awaited()
                calculate.assert_not_called()
                self.assertEqual(rules,original)

    async def test_legacy_date_range_keeps_valid_frozen_period(self):
        rules={'operation_period':'2099-01-01 ~ 2099-01-31','operation_hours':'09:00-18:00'}
        original=deepcopy(rules)
        result,error,db,calculate=await self.propose(rules)
        self.assertIsNone(error)
        self.assertTrue(result['synthetic_success'])
        schedule=calculate.call_args.args[1].weekly_operating_schedule
        self.assertEqual((schedule['period_type'],schedule['start_date'],schedule['end_date']),
                         ('SPECIFIC','2099-01-01','2099-01-31'))
        self.assertEqual(rules,original)

    async def test_existing_http_error_envelope_is_not_mistaken_for_success(self):
        import httpx
        from fastapi import FastAPI
        from starlette.exceptions import HTTPException as StarletteHTTPException
        app=FastAPI()
        app.add_exception_handler(StarletteHTTPException,app_main.http_exception_handler)
        @app.post('/api/events')
        async def fixture():
            raise HTTPException(status_code=500,detail={'code':'EVENT_PROPOSAL_FAILED','content':'synthetic'})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://fixture') as client:
            response=await client.post('/api/events')
        self.assertEqual(response.status_code,200)
        self.assertFalse(response.json()['success'])


    async def test_invalid_operation_hours_fail_closed_before_persistence(self):
        for hours in ['예약 시 협의', '09:00', '25:00-26:00',
                      {'월': 'synthetic-invalid'}, {'unknown': '09:00-18:00'}, ['09:00-18:00']]:
            with self.subTest(hours=hours):
                rules = {'operation_period_type': 'ALWAYS', 'operation_hours': hours}
                original = deepcopy(rules)
                result, error, db, calculate = await self.propose(rules)
                self.assertIsNone(result)
                self.assertEqual(error.status_code, 409)
                self.assertEqual(error.detail['code'], 'OPERATING_ORIGINAL_SCHEDULE_INVALID')
                self.assertNotIn('synthetic-invalid', str(error.detail))
                db.add.assert_not_called()
                db.commit.assert_not_awaited()
                calculate.assert_not_called()
                self.assertEqual(rules, original)

    async def test_valid_operation_hours_keep_projection_semantics(self):
        for hours in ['09:00~18:00', '22:00-02:00', {'월': '09:00-09:00', '화': '휴무'},
                      {'weekday': '09:00-18:00', 'weekend': '10:00-17:00', '화': '휴무'}]:
            with self.subTest(hours=hours):
                result, error, db, calculate = await self.propose({'operation_hours': hours})
                self.assertIsNone(error)
                self.assertTrue(result['synthetic_success'])
                self.assertEqual(db.commit.await_count, 2)
                schedule = calculate.call_args.args[1].weekly_operating_schedule
                self.assertEqual(len(schedule['days']), 7)
                if isinstance(hours, dict):
                    self.assertTrue(schedule['days'][0]['enabled'])
                    self.assertFalse(schedule['days'][1]['enabled'])

    async def test_invalid_frozen_schedule_http_contract_remains_failure(self):
        import httpx
        from fastapi import FastAPI
        from starlette.exceptions import HTTPException as StarletteHTTPException
        app = FastAPI()
        app.add_exception_handler(StarletteHTTPException, app_main.http_exception_handler)
        @app.post('/api/events/space-only')
        async def fixture():
            result, error, db, calculate = await self.propose({'operation_hours': 'synthetic-invalid'})
            db.commit.assert_not_awaited()
            calculate.assert_not_called()
            if error:
                raise error
            return result
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://fixture') as client:
            response = await client.post('/api/events/space-only')
        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json()['success'])
        self.assertEqual(response.json()['code'], 'OPERATING_ORIGINAL_SCHEDULE_INVALID')
        self.assertNotIn('synthetic-invalid', response.text)


    async def test_invalid_snapshot_does_not_fall_back_to_current_rules(self):
        from types import SimpleNamespace
        from app.services import operating_history_service
        space = Space(id=1, owner_id='u_2', name='synthetic',
                      opening_hours={'monday': '00:00-23:59'})
        snapshot = {'verified': True, 'rule_set': {'admin_rules': {'operation_hours': 'synthetic-invalid'}},
                    'opening_hours': {}, 'weekly_operating_schedule': None, 'norms': []}
        original = deepcopy(snapshot)
        event = SimpleNamespace(submitted_rule_snapshot=snapshot)
        with self.assertRaises(HTTPException) as raised:
            operating_history_service.frozen_policy_space(event, space)
        self.assertEqual(raised.exception.detail['code'], 'OPERATING_ORIGINAL_SCHEDULE_INVALID')
        self.assertEqual(snapshot, original)
        self.assertEqual(space.opening_hours, {'monday': '00:00-23:59'})
