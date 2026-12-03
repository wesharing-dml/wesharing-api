"""Owner-approved event capacity exceptions; disposable PostgreSQL only."""
import os
import unittest
from copy import deepcopy
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from sqlalchemy import select

from app.models.event_deliberations import EventDeliberation
from app.models.event_participants import EventParticipant
from app.routes import deliberations as routes, events as event_routes
from app.schemas.deliberations import GeneralDeliberationProviderDecisionRequest, ProposerOptionSelectRequest
from app.schemas.events import EventParticipationApplyRequest
from app.services import event_payment_service as payments
from app.services.event_policy_check_service import evaluate_event_policy_checks
from app.utils.participant_capacity import capacity_preview, normalize_option_capacity
from tests import test_operating_history as fixtures, test_qr_onsite_participation as qr_fixtures


LEGACY_CAPACITY_CONFLICT = '최대 20명 (공간 수용 인원 10명 이내로 조정 필요)'


class CapacityValueTests(unittest.TestCase):
    def test_number_and_reference_note_are_stored_separately(self):
        item = {'field': '참가 인원', 'adjusted': '최대 20명 (공간 기본 정원 10명)', 'attributed_to': 'fixture'}
        response = {'option_a': {'adjustments': [item]}, 'option_b': {'supports': []}}
        normalized = normalize_option_capacity(response)
        self.assertEqual(capacity_preview(normalized), (20, None))
        self.assertEqual(normalized['option_a']['adjustments'][0], {
            'field': '참가 인원', 'adjusted': 20, 'reason': '공간 기본 정원 10명', 'attributed_to': 'fixture',
        })
        self.assertEqual(response['option_a']['adjustments'][0]['adjusted'], '최대 20명 (공간 기본 정원 10명)')
        self.assertIs(normalized['option_b'], response['option_b'])
        cards = routes._build_apind_option_cards({**response, 'option_b': {'description': 'fixture'}})
        self.assertIn('공간 기본 정원 10명', cards[0].details[0])

    def test_conflicting_legacy_value_or_explicit_limit_in_note_is_not_normalized(self):
        for values in ({'adjusted': LEGACY_CAPACITY_CONFLICT},
                       {'adjusted': 20, 'reason': '공간 수용 인원 10명 이내로 조정 필요'}):
            with self.subTest(values=values):
                response = {'option_a': {'adjustments': [{'field': '참가 인원', **values}]}}
                self.assertEqual(capacity_preview(response), (None, 'CAPACITY_ADJUSTMENT_CONFLICT'))
                self.assertIs(normalize_option_capacity(response), response)


@unittest.skipUnless(os.getenv('OPERATING_HISTORY_TEST_DATABASE_URL'), 'Requires disposable PostgreSQL')
class GeneralCapacityApprovalTests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = fixtures.OperatingPostgresTests.asyncTearDown
    event = fixtures.OperatingPostgresTests.event

    async def asyncSetUp(self):
        await fixtures.OperatingPostgresTests.asyncSetUp(self)
        self.other.real_name = "검증용 참여자"
        self.other.phone_number = "01012345678"
        self.other.email = "capacity-fixture@example.invalid"
        await self.db.flush()
        self.meeting, _, _ = await self.event(-1, participants=60)
        self.meeting.status = 'deliberation_requested'
        self.meeting.lifecycle_status = 'DELIBERATION_IN_PROGRESS'
        self.meeting.proposal_check_status = 'GENERAL_DELIBERATION'
        self.meeting.approved_operation_conditions = None
        self.body = {'option_a': {'description': 'fixture', 'adjustments': [
            {'field': '참가 인원', 'original': '60명', 'adjusted': '20명'}]},
            'option_b': {'description': 'keep original', 'adjustments': []}}
        self.deliberation = EventDeliberation(event_id=self.meeting.id, space_id=self.space.id,
            proposer_id=self.proposer.id, proposal_content='synthetic fixture', status='PROVIDER_DECISION_PENDING',
            event_summary_snapshot={'expected_participants': 60},
            space_rule_summary=[{'field_key': 'max_capacity', 'detail': '10명'}], approval_context={
                'selected_option': {'option': 'A', 'selected_by': self.proposer.id},
                'api_and_d_deliberate': {'response_body': self.body}})
        self.db.add(self.deliberation)
        await self.db.flush()
        async def sessions():
            yield self.db
        self.enterContext(patch.object(routes, 'get_async_db', sessions))
        self.enterContext(patch.object(event_routes, 'get_async_db', sessions))
        self.notify = self.enterContext(patch.object(routes, '_notify_general_deliberation_final_result', AsyncMock()))
        self.enterContext(patch.object(routes, '_enqueue_general_deliberation_notification', AsyncMock()))
        self.enterContext(patch.object(routes, 'enqueue_local_rule_change_proposal_notification', AsyncMock()))

    async def decide(self, user=None, **extra):
        return await routes.submit_general_deliberation_provider_decision(self.deliberation.id,
            GeneralDeliberationProviderDecisionRequest.model_validate({'decision': 'PROCEED', **extra}),
            {'user_id': (user or self.owner).id}, self.db)

    async def add_participants(self, count):
        row = EventParticipant(event_id=self.meeting.id, user_id=self.proposer.id,
            participant_count=count, application_status='APPLIED')
        self.db.add(row)
        await self.db.flush()
        return row

    async def test_owner_approval_60_to_20_keeps_space_10_and_original_history(self):
        response = await self.client.post(f'/api/deliberations/{self.deliberation.id}/provider-decision',
            headers=self.headers(self.owner), json={'decision': 'PROCEED', 'expected_participants': 999})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json().get('status'), 'COMPLETED', response.text)
        await self.db.refresh(self.meeting)
        self.assertEqual(self.meeting.expected_participants, 20)
        self.assertEqual(self.meeting.approved_operation_conditions['participants'], 20)
        self.assertEqual(self.meeting.approved_operation_conditions['deliberation_id'], self.deliberation.id)
        self.assertEqual(self.space.max_capacity, 10)
        self.assertEqual(self.rule.admin_rules['max_capacity'], 10)
        context = self.deliberation.approval_context
        self.assertEqual(context['selected_option']['applied_event_adjustments']['baseline']['expected_participants'], 60)
        self.assertEqual(context['selected_option']['applied_event_adjustments']['applied'][0]['after'], 20)
        self.assertEqual(self.deliberation.event_summary_snapshot['expected_participants'], 60)
        self.assertEqual(context['api_and_d_deliberate']['response_body']['option_a']['adjustments'][0]['original'], '60명')
        adjusted = event_routes._adjusted_event_values(self.meeting, self.deliberation)
        self.assertEqual(adjusted['expected_participants'], 20)
        quote = await payments.get_payment_context_by_event_id(self.db, self.meeting.id, self.proposer.id)
        self.assertEqual(payments.build_event_payment_quote(quote[0], quote[2], quote[1])['breakdown']['expected_participants'], 20)
        preview = await routes.get_d9_final_preview(self.deliberation.id, locale='ko', accept_language=None,
            user_data={'user_id': self.owner.id}, db=self.db)
        self.assertEqual(preview.activity_preview.expected_participants, 20)
        self.assertEqual(preview.current_version.max_capacity, 60)
        self.assertEqual(preview.proposed_version.max_capacity, 20)

    async def test_selection_alone_does_not_approve_or_change_capacity(self):
        self.deliberation.status = 'IN_REVIEW'
        self.deliberation.approval_context = {'api_and_d_deliberate': {'response_body': self.body}}
        await self.db.flush()
        await routes.submit_proposer_option_selection(self.deliberation.id,
            ProposerOptionSelectRequest(selected_option='A'), {'user_id': self.proposer.id}, self.db)
        self.assertEqual(self.meeting.expected_participants, 60)
        self.assertIsNone(self.meeting.approved_operation_conditions)
        self.assertEqual(self.deliberation.status, 'PROVIDER_DECISION_PENDING')
        with self.assertRaises(HTTPException) as caught:
            await payments.get_payment_context_by_event_id(self.db, self.meeting.id, self.proposer.id)
        self.assertEqual(caught.exception.detail['code'], 'PAYMENT_NOT_AVAILABLE')
        self.assertEqual(self.space.max_capacity, 10)

    async def test_saved_a_with_clear_reference_can_be_approved_without_rewriting_the_option(self):
        value = '최대 20명 (공간 기본 정원 10명)'
        body = deepcopy(self.body)
        body['option_a']['adjustments'][0]['adjusted'] = value
        self.deliberation.approval_context = {'selected_option': {'option': 'A', 'selected_by': self.proposer.id},
            'api_and_d_deliberate': {'response_body': body}}
        await self.db.flush()
        await self.decide()
        self.assertEqual(self.meeting.expected_participants, 20)
        self.assertEqual(self.space.max_capacity, 10)
        self.assertEqual(self.deliberation.approval_context['api_and_d_deliberate']['response_body']['option_a']['adjustments'][0]['adjusted'], value)

    async def test_reported_saved_a_requires_correction_and_does_not_change_event(self):
        self.meeting.expected_participants = 30
        body = deepcopy(self.body)
        body['option_a']['adjustments'][0].update(original='30명', adjusted=LEGACY_CAPACITY_CONFLICT)
        self.deliberation.approval_context = {'selected_option': {'option': 'A', 'selected_by': self.proposer.id},
            'api_and_d_deliberate': {'response_body': body}}
        await self.db.flush()
        with self.assertRaises(HTTPException) as caught:
            await self.decide()
        self.assertEqual(caught.exception.detail['code'], 'CAPACITY_ADJUSTMENT_CONFLICT')
        self.assertEqual(self.meeting.expected_participants, 30)
        self.assertEqual(self.deliberation.status, 'PROVIDER_DECISION_PENDING')
        self.assertIsNone(self.meeting.approved_operation_conditions)
        self.notify.assert_not_awaited()
        self.deliberation.status = 'IN_REVIEW'
        await self.db.flush()
        with self.assertRaises(HTTPException) as selection:
            await routes.submit_proposer_option_selection(self.deliberation.id,
                ProposerOptionSelectRequest(selected_option='A'), {'user_id': self.proposer.id}, self.db)
        self.assertEqual(selection.exception.detail['code'], 'CAPACITY_ADJUSTMENT_CONFLICT')
        self.assertEqual(self.deliberation.status, 'IN_REVIEW')

    async def test_other_event_and_new_proposal_do_not_inherit_exception(self):
        await self.decide()
        other, _, _ = await self.event(-2, participants=20)
        other.approved_operation_conditions = None
        other.status = 'proposed'
        other.lifecycle_status = 'PROPOSED'
        result = evaluate_event_policy_checks(self.space, routes._general_deliberation_event_payload(other))
        capacity = next(i for i in result['items'] if i['sequence'] == 4)
        self.assertEqual(capacity['status'], 'FAIL')
        self.assertIsNone(other.approved_operation_conditions)
        self.assertEqual(other.expected_participants, 20)
        self.assertEqual(self.space.max_capacity, 10)

    async def test_existing_21_applicants_block_reduction_to_20(self):
        await self.add_participants(21)
        with self.assertRaises(HTTPException) as caught:
            await self.decide()
        self.assertEqual(caught.exception.detail['code'], 'CAPACITY_BELOW_EXISTING_PARTICIPANTS')
        self.assertEqual(self.meeting.expected_participants, 60)
        self.assertEqual(self.deliberation.status, 'PROVIDER_DECISION_PENDING')
        self.assertIsNone(self.meeting.approved_operation_conditions)
        self.notify.assert_not_awaited()

    async def test_cancelled_applications_do_not_block_but_approved_ones_do(self):
        row = await self.add_participants(21)
        row.application_status = 'APPROVED'
        await self.db.flush()
        with self.assertRaises(HTTPException):
            await self.decide()
        row.application_status = 'CANCELLED'
        await self.db.flush()
        await self.decide()
        self.assertEqual(self.meeting.expected_participants, 20)

    async def test_invalid_and_conflicting_capacity_values_fail_closed(self):
        for value in (0, -20, True, 20.5, '-20명', '20~30명', '20.5명', None, '2147483648'):
            with self.subTest(value=value):
                body = deepcopy(self.body)
                body['option_a']['adjustments'][0]['adjusted'] = value
                self.deliberation.approval_context = {'selected_option': {'option': 'A'},
                    'api_and_d_deliberate': {'response_body': body}}
                await self.db.flush()
                with self.assertRaises(HTTPException) as caught:
                    await self.decide()
                self.assertEqual(caught.exception.detail['code'], 'INVALID_CAPACITY_ADJUSTMENT')
                self.assertEqual(self.meeting.expected_participants, 60)
        body = deepcopy(self.body)
        body['option_a']['adjustments'].append({'field_key': 'max_capacity', 'value': 21})
        with self.assertRaises(HTTPException) as caught:
            await routes._validate_general_option_capacity(self.db, self.meeting, 'A', body)
        self.assertEqual(caught.exception.detail['code'], 'CAPACITY_ADJUSTMENT_CONFLICT')

    async def test_missing_stored_option_fails(self):
        self.deliberation.approval_context = {'selected_option': {'option': 'A'},
                                             'api_and_d_deliberate': {'response_body': {'option_b': {}}}}
        await self.db.flush()
        with self.assertRaises(HTTPException) as caught:
            await self.decide()
        self.assertEqual(caught.exception.detail['code'], 'INVALID_SELECTED_OPTION')
        self.assertEqual(self.meeting.expected_participants, 60)

    async def test_unauthorized_user_and_tampered_selection_fail(self):
        for user in (self.proposer, self.other):
            with self.assertRaises(HTTPException) as caught:
                await self.decide(user=user)
            self.assertEqual(caught.exception.status_code, 403)
        context = deepcopy(self.deliberation.approval_context)
        context['selected_option']['option'] = 'C'
        self.deliberation.approval_context = context
        await self.db.flush()
        with self.assertRaises(HTTPException) as caught:
            await self.decide()
        self.assertEqual(caught.exception.detail['code'], 'SELECTED_OPTION_REQUIRED')
        self.assertEqual(self.meeting.expected_participants, 60)

    async def test_duplicate_approval_does_not_duplicate_history_or_notify(self):
        await self.decide()
        history = deepcopy(self.deliberation.approval_context)
        with self.assertRaises(HTTPException) as caught:
            await self.decide()
        self.assertEqual(caught.exception.detail['code'], 'PROVIDER_DECISION_NOT_AVAILABLE')
        self.assertEqual(self.deliberation.approval_context, history)
        self.assertEqual(self.notify.await_count, 1)

    async def test_join_and_qr_use_approved_20_instead_of_space_10(self):
        await self.decide()
        await self.add_participants(18)
        with patch.object(event_routes, 'assert_transaction_allowed', AsyncMock()), \
             patch.object(event_routes, 'enqueue_push_notification', AsyncMock()), \
             patch.object(event_routes, '_enqueue_event_entry_notice_if_needed', AsyncMock()), \
             patch.object(event_routes, '_cancel_scheduled_event_entry_notice', AsyncMock()), \
             patch.object(event_routes, 'evaluate_award_and_notify_badges', AsyncMock()), \
             patch.object(event_routes, '_event_to_response', side_effect=lambda event, **kw: event):
            joined = await event_routes.join_event(self.meeting.id,
                EventParticipationApplyRequest(participant_count=1, agreed_event_policy=True),
                {'user_id': self.other.id}, self.db)
        self.assertEqual(joined.expected_participants, 20)
        # Nineteen booked seats are above the default ten, but a twentieth QR seat remains.
        with patch.object(event_routes, 'assert_transaction_allowed', AsyncMock(return_value={
                'proposer_id': self.proposer.id, 'owner_id': self.owner.id})), \
             patch.object(event_routes, 'assert_counterparties_allowed', AsyncMock()), \
             patch.object(event_routes, 'consent_status', AsyncMock(return_value={'required_consent_missing': False})):
            self.assertIsNone(await event_routes._prepare_qr_checkin_participant(self.db, self.meeting, self.owner.id))
        row = (await self.db.execute(select(EventParticipant).where(
            EventParticipant.event_id == self.meeting.id, EventParticipant.user_id == self.proposer.id))).scalar_one()
        row.participant_count = 19
        await self.db.flush()
        with patch.object(event_routes, 'assert_transaction_allowed', AsyncMock(return_value={
                'proposer_id': self.proposer.id, 'owner_id': self.owner.id})), \
             patch.object(event_routes, 'assert_counterparties_allowed', AsyncMock()), \
             patch.object(event_routes, 'consent_status', AsyncMock(return_value={'required_consent_missing': False})):
            with self.assertRaises(HTTPException) as caught:
                await event_routes._prepare_qr_checkin_participant(self.db, self.meeting, self.owner.id)
        self.assertEqual(caught.exception.detail['code'], 'EVENT_PARTICIPANT_LIMIT_EXCEEDED')
        self.assertEqual(self.space.max_capacity, 10)

    async def test_option_b_does_not_apply_option_a_capacity(self):
        context = deepcopy(self.deliberation.approval_context)
        context['selected_option']['option'] = 'B'
        self.deliberation.approval_context = context
        await self.db.flush()
        await self.decide()
        self.assertEqual(self.meeting.expected_participants, 60)
        self.assertEqual(self.meeting.approved_operation_conditions['participants'], 60)
        self.assertEqual(self.space.max_capacity, 10)




@unittest.skipUnless(os.getenv('QR_CHECKIN_TEST_DATABASE_URL'), 'Requires disposable PostgreSQL')
class GeneralCapacityQrFlowTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(qr_fixtures.QrOnsiteParticipationTests.setUpClass.__func__)
    asyncSetUp = qr_fixtures.QrOnsiteParticipationTests.asyncSetUp
    asyncTearDown = qr_fixtures.QrOnsiteParticipationTests.asyncTearDown
    rows_count = qr_fixtures.QrOnsiteParticipationTests.rows_count
    checkin = qr_fixtures.QrOnsiteParticipationTests.checkin

    async def test_owner_approved_twentieth_attendee_checks_in_and_twenty_first_is_blocked(self):
        from app.models.event_attendance_logs import EventAttendanceLog
        from app.models.event_payments import EventPayment
        from app.models.space_rule_sets import SpaceRuleSet
        from app.services import operating_history_service as history
        self.space.max_capacity = 10
        self.db.add(SpaceRuleSet(space_id=self.space.id, status='completed', is_active=True,
                                 admin_rules={'max_capacity': 10}))
        await self.db.flush()
        self.space, _ = await history.load_space(self.db, self.space.id)
        self.event.expected_participants = 60
        self.event.status = 'deliberation_requested'
        self.event.lifecycle_status = 'DELIBERATION_IN_PROGRESS'
        self.event.proposal_check_status = 'GENERAL_DELIBERATION'
        await history.freeze_submission(self.db, self.event, self.space)
        record = EventDeliberation(event_id=self.event.id, space_id=self.space.id,
            proposer_id=self.host.id, proposal_content='fixture', status='PROVIDER_DECISION_PENDING',
            space_rule_summary=[{'field_key': 'max_capacity', 'detail': '10명'}],
            approval_context={'selected_option': {'option': 'A', 'selected_by': self.host.id},
                'api_and_d_deliberate': {'response_body': {'option_a': {'adjustments': [
                    {'field': '참가 인원', 'original': '60명', 'adjusted': '20명'}]}}}})
        self.db.add(record)
        await self.db.flush()
        async def sessions():
            yield self.db
        with patch.object(routes, 'get_async_db', sessions), \
             patch.object(routes, '_notify_general_deliberation_final_result', AsyncMock()), \
             patch.object(routes, 'enqueue_local_rule_change_proposal_notification', AsyncMock()):
            await routes.submit_general_deliberation_provider_decision(record.id,
                GeneralDeliberationProviderDecisionRequest(decision='PROCEED'),
                {'user_id': self.owner.id}, self.db)
        self.assertEqual(self.event.expected_participants, 20)
        self.db.add(EventPayment(event_id=self.event.id, user_id=self.host.id,
                                payment_reference='general-capacity-fixture', status='COMPLETED'))
        self.event.lifecycle_status = 'PAYMENT_COMPLETED'
        self.db.add(EventParticipant(event_id=self.event.id, user_id=self.host.id,
                                     participant_count=18, application_status='APPROVED'))
        await self.db.commit()
        self.assertEqual((await self.checkin(user=self.visitor)).status, 'CHECKED_IN')
        self.assertEqual((await self.checkin(user=self.other)).status, 'CHECKED_IN')
        with self.assertRaises(HTTPException) as caught:
            await self.checkin(user=self.owner)
        self.assertEqual(caught.exception.detail['code'], 'EVENT_PARTICIPANT_LIMIT_EXCEEDED')
        self.assertEqual(await self.rows_count(EventAttendanceLog), 2)
        self.assertEqual(self.space.max_capacity, 10)
