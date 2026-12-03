"""Synthetic payment proof timeout checks: no provider calls, payments or service DB."""
import asyncio
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch

import httpx
import app.main
from fastapi import BackgroundTasks, FastAPI
from app.middlewares.auth import AuthMiddleware
from app.middlewares.request_logging import RequestLoggingMiddleware
from app.services import authledger_client as client
from app.services import did_business_service as business
from app.services import request_diagnostics as diagnostics


def sessions(db):
    context = AsyncMock()
    context.__aenter__.return_value = db
    return Mock(return_value=context)


class PaymentAuthledgerTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_contract_read_timeout_is_returned_once_without_automatic_post_retry(self):
        network = AsyncMock()
        post = network.__aenter__.return_value.post
        post.side_effect = httpx.ReadTimeout('synthetic read timeout')
        with patch.object(client.config,'DID_OUTAGE_BYPASS_ENABLED',False), \
             patch.object(client.config,'DID_SERVICE_URL','https://synthetic.invalid'), \
             patch.object(client.config,'DID_AUTH_TOKEN','synthetic-test-only'), \
             patch.object(client.httpx,'AsyncClient',return_value=network):
            status, result = await client.create_authledger_contract({'payload':{}},timeout=30)
        self.assertEqual(status,-1)
        self.assertEqual(result['code'],'DID_TIMEOUT')
        post.assert_awaited_once()

    def payment(self, payload=None):
        return Obj(status='COMPLETED', final_amount=0,
                   event=Obj(lifecycle_status='PAYMENT_COMPLETED',space=Obj()),
                   user=Obj(did_id='did:synthetic:holder'),external_payment_payload=payload or {})

    async def test_timeout_preserves_completed_payment_and_skips_usage_proof(self):
        payment=self.payment()
        db=AsyncMock()
        db.execute.return_value=Mock(scalar_one_or_none=Mock(return_value=payment))
        create=AsyncMock(return_value=(-1,{'code':'DID_TIMEOUT','message':''}))
        with patch.object(business,'AsyncSessionLocal',sessions(db)), \
             patch.object(business.config,'DID_OUTAGE_BYPASS_ENABLED',False), \
             patch.object(business.config,'DID_ISSUER_DID','did:synthetic:issuer'), \
             patch.object(business,'_build_contract_json',return_value={}), \
             patch.object(business,'create_authledger_contract',create), \
             patch.object(business,'_issue_usage_proof_with_retry',new_callable=AsyncMock) as issue:
            await business.create_contract_and_issue_usage_proof(1)
        self.assertEqual(payment.status,'COMPLETED')
        self.assertEqual(payment.event.lifecycle_status,'PAYMENT_COMPLETED')
        self.assertEqual(payment.final_amount,0)
        self.assertFalse(payment.external_payment_payload['did_contract']['success'])
        self.assertEqual(payment.external_payment_payload['did_contract']['response_body']['code'],'DID_TIMEOUT')
        self.assertEqual(payment.external_payment_payload['did_usage_proof']['code'],'CONTRACT_CREATE_FAILED')
        issue.assert_not_awaited()
        create.assert_awaited_once()
        db.commit.assert_awaited_once()
        self.assertTrue(db.execute.call_args.args[0]._for_update_arg is not None)

    async def test_already_successful_contract_and_proof_are_never_reissued(self):
        payload={'did_contract':{'success':True},'did_usage_proof':{'success':True}}
        payment=self.payment(payload)
        db=AsyncMock()
        db.execute.return_value=Mock(scalar_one_or_none=Mock(return_value=payment))
        with patch.object(business,'AsyncSessionLocal',sessions(db)), \
             patch.object(business,'create_authledger_contract',new_callable=AsyncMock) as create, \
             patch.object(business,'_issue_usage_proof_with_retry',new_callable=AsyncMock) as issue:
            await business.create_contract_and_issue_usage_proof(1)
        create.assert_not_awaited()
        issue.assert_not_awaited()
        db.commit.assert_not_awaited()
        self.assertIs(payment.external_payment_payload,payload)

    async def test_http_response_completes_before_background_work_but_total_timer_waits(self):
        app=FastAPI()
        app.add_middleware(AuthMiddleware)
        app.add_middleware(RequestLoggingMiddleware)
        release=asyncio.Event()
        started=asyncio.Event()
        sent=asyncio.Event()
        messages=[]
        async def background():
            started.set()
            await release.wait()
        @app.patch('/health/payment-timeout-fixture')
        async def route(background_tasks: BackgroundTasks):
            background_tasks.add_task(background)
            return {'status':'COMPLETED'}
        async def send(message):
            messages.append(message)
            if message['type']=='http.response.body' and not message.get('more_body',False):
                sent.set()
        async def receive():
            await asyncio.Event().wait()
        scope={'type':'http','asgi':{'version':'3.0','spec_version':'2.3'},'http_version':'1.1',
               'method':'PATCH','scheme':'http','path':'/health/payment-timeout-fixture',
               'raw_path':b'/health/payment-timeout-fixture','query_string':b'','headers':[],
               'server':('fixture',80),'client':('127.0.0.1',1)}
        with patch.object(diagnostics,'report') as report:
            task=asyncio.create_task(app(scope,receive,send))
            try:
                await asyncio.wait_for(started.wait(),2)
                await asyncio.wait_for(sent.wait(),2)
                self.assertFalse(task.done())
                report.assert_not_called()
                self.assertEqual(next(m for m in messages if m['type']=='http.response.start')['status'],200)
            finally:
                release.set()
                await asyncio.wait_for(task,2)
            report.assert_called_once()
            self.assertEqual(report.call_args.kwargs['status'],200)
            self.assertGreaterEqual(report.call_args.kwargs['elapsed_ms'],report.call_args.kwargs['header_ms'])
