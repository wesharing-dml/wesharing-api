import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch

import app.main
from fastapi import HTTPException
from starlette.requests import Request
from app.middlewares.auth import require_auth
from app.routes import users
from app.schemas.users import UserStatus, ValidateVerificationCodeRequest
from app.services import authledger_client as client, did_business_service as business, did_auth_service as auth


def session_context(db):
    ctx = AsyncMock()
    ctx.__aenter__.return_value = db
    return Mock(return_value=ctx)


class DIDOutageTests(unittest.IsolatedAsyncioTestCase):
    async def test_every_external_action_is_suppressed_and_not_real_issuance(self):
        with patch.object(client.config, 'DID_OUTAGE_BYPASS_ENABLED', True), patch.object(client.httpx, 'AsyncClient') as network:
            for action in ('issue', 'verify', 'revoke', 'contract'):
                status, result = await client._post_authledger('/unused', {}, action=action)
                self.assertEqual(status, 202)
                self.assertTrue(result['bypassed'])
                self.assertFalse(result['actual_success'])
                self.assertNotIn('did', result)
                self.assertNotIn('vcType', result)
                recorded = business._result_payload({}, status, result)
                self.assertEqual(recorded['success'], action == 'verify')
                self.assertEqual(recorded['pending_recovery'], action != 'verify')
            network.assert_not_called()

    async def test_disabling_flag_restores_real_external_call_and_denial(self):
        response = Mock(status_code=200, json=Mock(return_value={'code':'403','success':False}))
        ctx = AsyncMock(); ctx.__aenter__.return_value.post.return_value = response
        with patch.object(client.config, 'DID_OUTAGE_BYPASS_ENABLED', False), patch.object(client.config, 'DID_AUTH_TOKEN', 'test'), patch.object(client.config, 'DID_SERVICE_URL', 'http://example.invalid'), patch.object(client.httpx, 'AsyncClient', return_value=ctx):
            status, result = await client.verify_authledger_vp({})
            self.assertFalse(business._authledger_success(status, result))
            ctx.__aenter__.return_value.post.assert_awaited_once()

    async def test_login_outage_gate_does_not_bypass_email_code(self):
        user = Obj(id=82, email='ordinary@example.org', status=UserStatus.ACTIVE, did_id=None,
                   did_signup_vc_type=None, login_verification_code='111111')
        db = AsyncMock(); db.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=user))
        async def sessions(): yield db
        with patch.object(users.config, 'DID_OUTAGE_BYPASS_ENABLED', True), patch.object(users, 'get_async_db', sessions), patch.object(users, 'verify_signup_membership_proof', AsyncMock()) as verify:
            denied = await users.validate_signin_code(ValidateVerificationCodeRequest(request_type='SIGNIN_USER', email=user.email, code='222222'), 'ko', None, db)
            self.assertFalse(denied.success)
            self.assertEqual(denied.error, 'INVALID_CODE')
            allowed = await users.validate_signin_code(ValidateVerificationCodeRequest(request_type='SIGNIN_USER', email=user.email, code='111111'), 'ko', None, db)
            self.assertTrue(allowed.success)
            self.assertEqual(allowed.did_verification_warning, 'DID_OUTAGE_BYPASSED')
            verify.assert_not_awaited()
        with patch.object(users.config, 'DID_OUTAGE_BYPASS_ENABLED', False):
            error, _ = await users._validate_active_user_signup_proof(user)
            self.assertEqual(error, 'DID_SIGNUP_PROOF_NOT_READY')

    async def test_unverified_did_cannot_claim_an_identity_or_privileges(self):
        with patch.object(auth.config, 'DID_OUTAGE_BYPASS_ENABLED', True), patch.object(auth, 'verify_authledger_vp', AsyncMock()) as verify:
            result = await auth.verify_did_token_with_authledger('{"did":"u_82","can_register":true}')
            self.assertTrue(result.verified)
            self.assertTrue(result.bypassed)
            self.assertNotEqual(result.anonymous_id, 'u_82')
            self.assertFalse(result.can_register)
            verify.assert_not_awaited()
            with self.assertRaises(HTTPException) as error:
                require_auth(Request({'type':'http','headers':[]}))
            self.assertEqual(error.exception.status_code, 401)

    async def test_signup_issuance_does_not_fabricate_or_overwrite_did(self):
        for did in (None, 'existing-did'):
            user = Obj(id=82, did_id=did, did_signup_vc_type='real-vc' if did else None)
            db = AsyncMock(); db.get.return_value = user
            with patch.object(business.config, 'DID_OUTAGE_BYPASS_ENABLED', True), patch.object(business, 'AsyncSessionLocal', session_context(db)), patch.object(business, 'issue_authledger_vc', AsyncMock()) as issue:
                await business.issue_signup_membership_proof(82)
                self.assertEqual(user.did_id, did)
                issue.assert_not_awaited()
                db.commit.assert_not_awaited()

    async def test_owner_verification_keeps_owner_guard_and_accepts_missing_vc(self):
        space = Obj(id=338, owner_id='u_82', deleted_at=None)
        owner = Obj(id=82, deleted_at=None, did_id=None)
        db = AsyncMock(); db.get.side_effect = [space, space, owner]
        with patch.object(business.config, 'DID_OUTAGE_BYPASS_ENABLED', True), patch.object(business, 'AsyncSessionLocal', session_context(db)), patch.object(business, 'verify_authledger_vp', AsyncMock()) as verify:
            denied = await business.verify_space_ownership_proof(338, 99)
            self.assertFalse(denied['success'])
            self.assertEqual(denied['code'], 'SPACE_OWNER_MISMATCH')
            allowed = await business.verify_space_ownership_proof(338, 82)
            self.assertTrue(allowed['success'])
            self.assertFalse(allowed['actual_success'])
            verify.assert_not_awaited()

    async def test_deferred_owner_reissue_preserves_genuine_proof(self):
        proof = {'success':True, 'response_body':{'vcType':'real-vc'}}
        space = Obj(id=338, owner_id='u_82', deleted_at=None, space_infos={'did_owner_proof':proof})
        db = AsyncMock(); db.get.side_effect = [space, Obj(id=82)]
        with patch.object(business.config, 'DID_OUTAGE_BYPASS_ENABLED', True), patch.object(business, 'AsyncSessionLocal', session_context(db)), patch.object(business, 'issue_authledger_vc', AsyncMock()) as issue:
            await business.issue_space_ownership_proof(338, force_reissue=True)
            self.assertIs(space.space_infos['did_owner_proof'], proof)
            self.assertTrue(space.space_infos['did_owner_issue_deferred']['pending_recovery'])
            issue.assert_not_awaited()

    async def test_payment_deferral_preserves_money_and_existing_contract(self):
        contract = {'success':True, 'response_body':{'contractId':'real-contract'}}
        payment = Obj(id=1456, status='COMPLETED', final_amount=22800, user=Obj(did_id=None),
            event=Obj(space=Obj()), external_payment_payload={'did_contract':contract})
        db = AsyncMock(); db.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=payment))
        with patch.object(business.config, 'DID_OUTAGE_BYPASS_ENABLED', True), patch.object(business, 'AsyncSessionLocal', session_context(db)), patch.object(business, 'create_authledger_contract', AsyncMock()) as create, patch.object(business, 'issue_authledger_vc', AsyncMock()) as issue:
            await business.create_contract_and_issue_usage_proof(1456)
            self.assertIs(payment.external_payment_payload['did_contract'], contract)
            self.assertFalse(payment.external_payment_payload['did_usage_proof']['success'])
            self.assertTrue(payment.external_payment_payload['did_usage_proof']['pending_recovery'])
            self.assertEqual((payment.status, payment.final_amount), ('COMPLETED', 22800))
            create.assert_not_awaited(); issue.assert_not_awaited()

    async def test_usage_verify_still_requires_a_completed_payment(self):
        db = AsyncMock(); db.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=None))
        with patch.object(business.config, 'DID_OUTAGE_BYPASS_ENABLED', True), patch.object(business, 'AsyncSessionLocal', session_context(db)):
            result = await business.verify_usage_proof_for_event_user(1589, 99)
            self.assertFalse(result['success'])
            self.assertEqual(result['code'], 'COMPLETED_USAGE_PAYMENT_NOT_FOUND')

    async def test_revocation_stays_pending_instead_of_claiming_revoked(self):
        with patch.object(business.config, 'DID_OUTAGE_BYPASS_ENABLED', True), patch.object(business, 'revoke_authledger_vc', AsyncMock()) as revoke:
            result = await business._revoke_holder_vc('existing-did', 'real-vc', 'deleted')
            self.assertFalse(result['success'])
            self.assertTrue(result['pending_recovery'])
            self.assertFalse(result['actual_success'])
            revoke.assert_not_awaited()

    async def test_usage_verify_does_not_allow_deleted_or_cancelled_entities(self):
        for closed in ('user_deleted', 'event_deleted', 'cancelled', None):
            user = Obj(deleted_at=1 if closed == 'user_deleted' else None)
            event = Obj(deleted_at=1 if closed == 'event_deleted' else None, space=Obj(),
                status='cancelled' if closed == 'cancelled' else 'risk_completed', lifecycle_status='PAYMENT_COMPLETED')
            db = AsyncMock(); db.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=Obj(user=user, event=event)))
            with patch.object(business.config, 'DID_OUTAGE_BYPASS_ENABLED', True), patch.object(business, 'AsyncSessionLocal', session_context(db)):
                result = await business.verify_usage_proof_for_event_user(1589, 82)
                self.assertEqual(result['success'], closed is None)
