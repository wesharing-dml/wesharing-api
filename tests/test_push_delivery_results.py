import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from firebase_admin import exceptions, messaging

import app.main  # noqa: F401 - load model relationships
from app.services import fcm_service, push_notification_service as push


class PushDeliveryResultsTests(unittest.IsolatedAsyncioTestCase):
    def test_mixed_fcm_results_return_positions_and_safe_codes_only(self):
        response = SimpleNamespace(success_count=1, failure_count=2, responses=[
            SimpleNamespace(success=False, exception=messaging.UnregisteredError('sensitive-token-must-not-appear')),
            SimpleNamespace(success=True, exception=None),
            SimpleNamespace(success=False, exception=exceptions.InvalidArgumentError('private-payload-must-not-appear')),
        ])
        with patch.object(fcm_service, 'initialize_fcm', return_value=True), patch.object(
            fcm_service.messaging, 'send_each_for_multicast', return_value=response,
        ):
            result = fcm_service.send_multicast_notification(tokens=['fixture-a','fixture-b','fixture-c'], title='fixture', body='fixture')
        self.assertEqual(result['reason'], 'FCM_PARTIAL_FAILURE')
        self.assertEqual(result['token_results'], [
            {'index':0,'success':False,'error_code':'UNREGISTERED'},
            {'index':1,'success':True,'error_code':None},
            {'index':2,'success':False,'error_code':'INVALID_ARGUMENT'},
        ])
        self.assertNotIn('fixture-a', json.dumps(result))
        self.assertNotIn('must-not-appear', json.dumps(result))

    def test_all_invalid_and_batch_exceptions_preserve_safe_failure_reason(self):
        response=SimpleNamespace(success_count=0,failure_count=1,responses=[
            SimpleNamespace(success=False,exception=messaging.UnregisteredError('private-token'))])
        with patch.object(fcm_service,'initialize_fcm',return_value=True), patch.object(
            fcm_service.messaging,'send_each_for_multicast',return_value=response,
        ) as send:
            result=fcm_service.send_multicast_notification(tokens=['fixture'],title='fixture',body='fixture')
            self.assertEqual(result['reason'],'UNREGISTERED')
            send.side_effect=exceptions.UnavailableError('private-token')
            result=fcm_service.send_multicast_notification(tokens=['fixture'],title='fixture',body='fixture')
            self.assertEqual(result['reason'],'UNAVAILABLE')
            self.assertNotIn('private-token',json.dumps(result))

    async def dispatch(self, result):
        notification=SimpleNamespace(id=5,user_id=7,title='fixture',body='fixture',notification_type='SYSTEM_NOTICE',
            action_code=None,target_endpoint=None,target_method='GET',target_params=None,payload={},send_attempt_count=0)
        tokens=[SimpleNamespace(id=1,fcm_token='invalid-fixture',is_active=True),
                SimpleNamespace(id=2,fcm_token='valid-fixture',is_active=True)]
        db=AsyncMock()
        db.execute.side_effect=[Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=[notification])))),
            Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=tokens))))]+[Mock(rowcount=1)]*2
        with patch.object(push.fcm_service,'send_multicast_notification',return_value=result):
            sent=await push.dispatch_pending_push_notifications(db)
        return notification,db,sent

    async def test_partial_success_deactivates_only_unregistered_and_records_failure(self):
        n,db,sent=await self.dispatch({'success':True,'reason':'FCM_PARTIAL_FAILURE','success_count':1,'failure_count':1,
            'token_results':[{'index':0,'success':False,'error_code':'UNREGISTERED'},{'index':1,'success':True}]})
        self.assertEqual((sent,n.delivery_status),(1,'SENT'))
        errors=json.loads(n.last_error)
        self.assertEqual(errors['failed_tokens'],[{'token_id':1,'code':'UNREGISTERED'}])
        self.assertNotIn('invalid-fixture',n.last_error)
        update=db.execute.call_args_list[2].args[0]
        self.assertIn('user_push_tokens.fcm_token',str(update))
        self.assertIn('user_push_tokens.user_id',str(update))

    async def test_payload_and_transient_errors_do_not_deactivate_tokens(self):
        for code in ['INVALID_ARGUMENT','SENDER_ID_MISMATCH','UNAVAILABLE','THIRD_PARTY_AUTH_ERROR']:
            with self.subTest(code=code):
                n,db,sent=await self.dispatch({'success':False,'reason':code,'failure_count':2,
                    'token_results':[{'index':i,'success':False,'error_code':code} for i in [0,1]]})
                self.assertEqual((sent,n.delivery_status),(0,'FAILED'))
                self.assertEqual(db.execute.await_count,2)
                self.assertEqual(json.loads(n.last_error)['code'],code)

    async def test_dry_run_does_not_deactivate_tokens(self):
        _,db,_=await self.dispatch({'success':False,'reason':'UNREGISTERED','dry_run':True,
            'token_results':[{'index':0,'success':False,'error_code':'UNREGISTERED'}]})
        self.assertEqual(db.execute.await_count,2)

    async def test_no_tokens_keeps_inbox_notification_and_explicit_reason(self):
        n,_,sent=await self.dispatch({'success':False,'reason':'NO_TOKENS','failure_count':0})
        self.assertEqual((sent,n.delivery_status),(0,'FAILED'))
        self.assertEqual(json.loads(n.last_error)['code'],'NO_TOKENS')
