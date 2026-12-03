import unittest
from unittest.mock import AsyncMock, patch

import app.main
from fastapi import HTTPException
from app.routes import did as routes
from app.schemas.did import DIDIssueCredentialRequest, DIDRevokeCredentialRequest, DIDCreateContractRequest
from app.services.authledger_client import authledger_response_succeeded
from app.services.did_auth_service import _extract_bool_verified
from app.services.did_business_service import _authledger_success


class DIDResponseTests(unittest.IsolatedAsyncioTestCase):
    def test_every_verifier_rejects_errors_inside_a_success_envelope(self):
        for data in ({'errorMessage':'abandoned: abandoned','errorCode':None},
                     {'verified':False}, {'errorCode':'905'}):
            body={'resultCode':'200','resultMessage':'SUCCESS','data':data}
            self.assertFalse(authledger_response_succeeded(200,body))
            self.assertFalse(_authledger_success(200,body))
            self.assertFalse(_extract_bool_verified(body,200))
            self.assertFalse(routes._authledger_verified(200,body))

    def test_genuine_proofs_and_legacy_response_formats_succeed(self):
        for body in ({'resultCode':'200','data':{'proofs':[{'vcType':'new-vc'}]}},
                     {'code':'200','success':True}, {'verified':True}):
            self.assertTrue(authledger_response_succeeded(200,body))
        self.assertFalse(authledger_response_succeeded(200,{'resultCode':'500'}))
        self.assertFalse(authledger_response_succeeded(503,{'resultCode':'200'}))

    async def test_raw_write_endpoints_do_not_claim_business_errors_as_success(self):
        body={'resultCode':'200','data':{'errorMessage':'upstream failed'}}
        for function,network,request in (
            (routes.issue_did_credential,'issue_authledger_vc',DIDIssueCredentialRequest()),
            (routes.revoke_did_credential,'revoke_authledger_vc',DIDRevokeCredentialRequest(vc_type=1)),
            (routes.create_did_contract,'create_authledger_contract',DIDCreateContractRequest(booking_code='test'))):
            with patch.object(routes,network,AsyncMock(return_value=(200,body))):
                with self.assertRaises(HTTPException) as error:
                    await function(request,_user={})
                self.assertEqual(error.exception.status_code,502)
