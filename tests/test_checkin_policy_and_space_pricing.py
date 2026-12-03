"""Regression coverage for QR event resolution and space-card pricing."""
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException
from starlette.requests import Request

import app.main  # noqa: F401 -- Register ORM relationships as on API startup.
from app.models.spaces import Space
from app.models.space_rule_sets import SpaceRuleSet
from app.routes.events import qr_checkin_event
from app.routes.spaces import _space_response, _space_response_with_distance
from app.schemas.events import EventQrCheckInRequest
from app.services.api_and_d_mapper import api_and_d_search_result_to_our_item
from app.services import policy_access_service as policy


def space_with_pricing(pricing=None, *, fee_policy='유료', fee_amount=15000):
    space = Space(
        id=1, space_id='pricing-fixture', name='fixture', space_type='실내',
        address='fixture', owner_id='u_2', status='completed', amenities={},
        accessibility={}, sensors={}, rating=0, is_verified=False,
        fee_policy=fee_policy, fee_amount=fee_amount, fee_duration=1,
        fee_time_unit='hours', fee_amount_unit='KRW', timezone='Asia/Seoul',
    )
    space.space_rule_sets = [] if pricing is None else [SpaceRuleSet(
        id=1, space_id=1, is_active=True, status='completed', admin_rules={'pricing': pricing},
    )]
    return space


class SpacePricingResponseTests(unittest.TestCase):
    def test_legacy_paid_policy_survives_serialization(self):
        space = space_with_pricing()
        result = _space_response(space).model_dump()
        self.assertEqual((result['fee_type'], result['fee_amount'], result['is_free']), ('유료', 15000, False))
        self.assertEqual(space.fee_policy, '유료')

    def test_active_paid_rule_overrides_legacy_free_columns(self):
        space = space_with_pricing({'is_free': False, 'base_fee_per_hour': 20000}, fee_policy='무료', fee_amount=0)
        result = _space_response(space)
        self.assertEqual((result.fee_type, result.fee_amount, result.is_free), ('유료', 20000, False))
        self.assertEqual(space.fee_policy, '무료')
        self.assertEqual(space.fee_amount, 0)

    def test_active_free_rule_overrides_legacy_paid_columns(self):
        result = _space_response(space_with_pricing({'is_free': True, 'base_fee_per_hour': 0}))
        self.assertEqual((result.fee_type, result.fee_amount, result.is_free), ('무료', 0, True))

    def test_distance_and_apind_results_match_normal_space_pricing(self):
        space = space_with_pricing({'is_free': False, 'base_fee_per_hour': 20000}, fee_policy='무료', fee_amount=0)
        normal = _space_response(space).model_dump()
        local = _space_response_with_distance(space, 2.5).model_dump()
        external = api_and_d_search_result_to_our_item({'space_id': space.space_id}, space)
        for field in ('fee_type', 'fee_policy', 'fee_amount', 'fee_duration', 'fee_time_unit', 'fee_amount_unit', 'is_free'):
            self.assertEqual(local[field], normal[field])
            self.assertEqual(external[field], normal[field])
        self.assertEqual(local['distance_km'], 2.5)


class CheckinPolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_qr_without_path_event_id_reaches_endpoint_validation(self):
        request = Request({'type': 'http', 'method': 'POST', 'path': '/api/events/runtime/qr-checkin',
                           'headers': [(b'authorization', b'Bearer fixture')], 'endpoint': qr_checkin_event, 'path_params': {}})
        with patch('app.routes.users.get_user_from_token', return_value={'user_id': 456}), \
             patch.object(policy, 'consent_status', new_callable=AsyncMock, return_value={'required_consent_missing': False}), \
             patch.object(policy, 'active_sanctions', new_callable=AsyncMock, return_value=[]), \
             patch.object(policy, 'confirmed_trade_access', new_callable=AsyncMock) as trade:
            await policy.enforce_activity_access(request, AsyncMock())
        trade.assert_not_awaited()

    async def test_confirmed_trade_with_missing_consent_is_allowed_and_audited(self):
        db = AsyncMock()
        with patch.object(policy, 'confirmed_trade_access', new_callable=AsyncMock, return_value=True), \
             patch.object(policy, 'consent_status', new_callable=AsyncMock, return_value={'required_consent_missing': True}), \
             patch.object(policy, 'active_sanctions', new_callable=AsyncMock, return_value=[]), \
             patch.object(policy, 'audit', new_callable=AsyncMock) as audit:
            await policy.enforce_confirmed_trade_access(db, 123, 456, 'qr_checkin_event')
        audit.assert_awaited_once()
        self.assertEqual(audit.await_args.kwargs['details']['event_id'], 123)
        db.commit.assert_awaited_once()

    async def test_unconfirmed_trade_is_rejected(self):
        with patch.object(policy, 'confirmed_trade_access', new_callable=AsyncMock, return_value=False):
            with self.assertRaises(HTTPException) as caught:
                await policy.enforce_confirmed_trade_access(AsyncMock(), 123, 456, 'qr_checkin_event')
        self.assertEqual(caught.exception.detail['code'], 'CONFIRMED_TRADE_REQUIRED')

    async def invoke_qr_route(self, *, trade_allowed):
        qr = SimpleNamespace(id=5, event_id=123, expires_at=datetime.utcnow() + timedelta(hours=1), is_active=True, deleted_at=None)
        event = SimpleNamespace(id=123, proposer_id=2, lifecycle_status='PAYMENT_COMPLETED')
        participant = SimpleNamespace(deleted_at=None, application_status='APPLIED')
        db = AsyncMock()
        db.execute.side_effect = [Mock(scalar_one_or_none=Mock(return_value=qr)), Mock(scalar_one_or_none=Mock(return_value=event)), Mock(scalar_one_or_none=Mock(return_value=participant))]
        with patch('app.routes.events.policy_lock', new_callable=AsyncMock), \
             patch.object(policy, 'confirmed_trade_access', new_callable=AsyncMock, return_value=trade_allowed) as access, \
             patch.object(policy, 'consent_status', new_callable=AsyncMock, return_value={'required_consent_missing': False}), \
             patch.object(policy, 'active_sanctions', new_callable=AsyncMock, return_value=[]), \
             patch('app.routes.events._event_time_state', return_value='in_use'), \
             patch('app.routes.events.verify_usage_proof_for_event_user', new_callable=AsyncMock,
                   side_effect=HTTPException(418, detail={'code': 'DID_CHECK_REACHED'})) as did:
            with self.assertRaises(HTTPException) as caught:
                await qr_checkin_event(request=EventQrCheckInRequest(qr_token='fixture-qr'), qr_token=None,
                                       locale=None, accept_language=None, user_data={'user_id': 456}, db=db)
        access.assert_awaited_once_with(db, 123, 456)
        return caught.exception.detail['code'], did, db

    async def test_valid_qr_resolves_its_event_before_authorization(self):
        code, did, db = await self.invoke_qr_route(trade_allowed=True)
        self.assertEqual(code, 'DID_CHECK_REACHED')
        did.assert_awaited_once_with(123, 2, db=db)

    async def test_valid_qr_cannot_grant_an_unconfirmed_participant_access(self):
        code, did, _db = await self.invoke_qr_route(trade_allowed=False)
        self.assertEqual(code, 'CONFIRMED_TRADE_REQUIRED')
        did.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
