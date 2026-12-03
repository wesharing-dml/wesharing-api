import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import app.main
from app.services import did_business_service as did


class SignupVCTypeTests(unittest.IsolatedAsyncioTestCase):
    async def test_issue_verify_and_revoke_use_the_returned_user_specific_type(self):
        user = SimpleNamespace(id=82, did_id=None, did_signup_vc_type=None, deleted_at=None)
        db = AsyncMock(); db.get.return_value = user
        context = AsyncMock(); context.__aenter__.return_value = db
        for vc_type in ('1', 'new-signup-vc-20261013'):
            with patch.object(did.config, 'DID_OUTAGE_BYPASS_ENABLED', False), \
                 patch.object(did, 'AsyncSessionLocal', Mock(return_value=context)), \
                 patch.object(did, '_normalize_signup_credential', return_value={'id':82}), \
                 patch.object(did, 'issue_authledger_vc', AsyncMock(return_value=(200, {'code':'200', 'data':{'did':'issued-did', 'vcType':vc_type}}))), \
                 patch.object(did, 'verify_authledger_vp', AsyncMock(return_value=(200, {'code':'200'}))) as verify, \
                 patch.object(did, 'revoke_authledger_vc', AsyncMock(return_value=(200, {'code':'200'}))) as revoke:
                await did.issue_signup_membership_proof(82)
                self.assertEqual(user.did_signup_vc_type, vc_type)
                self.assertTrue((await did.verify_signup_membership_proof(82))['success'])
                self.assertEqual(verify.await_args.args[0]['payload']['proofs'][0]['vcType'], vc_type)
                await did.revoke_signup_membership_proof(82)
                self.assertEqual(revoke.await_args.args[0]['payload']['vcType'], vc_type)

    async def test_missing_response_type_does_not_save_a_guessed_type(self):
        user = SimpleNamespace(id=82, did_id=None, did_signup_vc_type=None)
        db = AsyncMock(); db.get.return_value = user
        context = AsyncMock(); context.__aenter__.return_value = db
        with patch.object(did.config, 'DID_OUTAGE_BYPASS_ENABLED', False), \
             patch.object(did, 'AsyncSessionLocal', Mock(return_value=context)), \
             patch.object(did, '_normalize_signup_credential', return_value={'id':82}), \
             patch.object(did, 'issue_authledger_vc', AsyncMock(return_value=(200, {'code':'200', 'did':'issued-did'}))):
            await did.issue_signup_membership_proof(82)
            self.assertIsNone(user.did_id)
            self.assertIsNone(user.did_signup_vc_type)
            db.commit.assert_not_awaited()

    async def test_missing_saved_type_never_uses_a_fixed_type_for_verify_or_revoke(self):
        user = SimpleNamespace(id=82, did_id='existing-did', did_signup_vc_type=None, deleted_at=None)
        db = AsyncMock(); db.get.return_value = user
        context = AsyncMock(); context.__aenter__.return_value = db
        with patch.object(did.config, 'DID_OUTAGE_BYPASS_ENABLED', False), \
             patch.object(did, 'AsyncSessionLocal', Mock(return_value=context)), \
             patch.object(did, 'verify_authledger_vp', AsyncMock()) as verify, \
             patch.object(did, 'revoke_authledger_vc', AsyncMock()) as revoke:
            self.assertEqual((await did.verify_signup_membership_proof(82))['code'], 'ISSUED_VC_TYPE_MISSING')
            await did.revoke_signup_membership_proof(82)
            verify.assert_not_awaited(); revoke.assert_not_awaited()
