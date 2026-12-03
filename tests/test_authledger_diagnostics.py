"""Payload-free transport/flow diagnostics using fixtures only, never real providers."""
import asyncio
import json
import unittest
from functools import partial
from unittest.mock import AsyncMock, patch

import httpx

from app.services import authledger_client as client
from app.services import authledger_diagnostics as diag
from uuid import uuid4


class AuthledgerDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def records(self, logger):
        return [json.loads(call.args[0]) for call in logger.info.call_args_list]

    async def test_trace_info_and_exception_message_are_never_logged(self):
        secret = 'SENSITIVE_SENTINEL'
        with patch.object(diag, 'logger') as logger:
            trace = diag.AuthledgerTrace('contract', 30)
            for phase in ['connection.connect_tcp', 'connection.start_tls',
                          'http11.send_request_headers', 'http11.send_request_body']:
                await trace.trace(phase + '.started', {'secret': secret})
                await trace.trace(phase + '.complete', {'secret': secret})
            await trace.trace('http11.receive_response_headers.started', {'secret': secret})
            await trace.trace('http11.receive_response_headers.failed', {'exception': httpx.ReadTimeout(secret)})
            await trace.trace(secret + '.complete', {'secret': secret})
            trace.finish(exc=httpx.ReadTimeout(secret))
        records = self.records(logger)
        self.assertNotIn(secret, json.dumps(records))
        last = records[-1]
        self.assertEqual(last['pending_stages'], ['http11.receive_response_headers'])
        self.assertTrue(last['request_body_sent'])
        self.assertFalse(last['response_headers_received'])
        self.assertEqual(last['remote_outcome'], 'unknown')
        self.assertEqual(last['error_type'], 'ReadTimeout')
        self.assertEqual(len({r['call_id'] for r in records}), 1)

    async def test_correlation_and_context_reset_on_error(self):
        state = {"request_id": str(uuid4())}
        token = diag.current.set(state)
        @diag.traced_payment_proof
        async def failure():
            with diag.stage('db_commit'):
                raise RuntimeError('PRIVATE_DATABASE_DETAILS')
        try:
            with patch.object(diag, 'logger') as logger:
                with self.assertRaises(RuntimeError):
                    await failure()
            records = self.records(logger)
            self.assertEqual({r['request_id'] for r in records}, {state['request_id']})
            self.assertEqual(len({r['flow_id'] for r in records}), 1)
            self.assertIsNotNone(records[0]['flow_id'])
            self.assertEqual(records[-1]['outcome'], 'failed')
            self.assertNotIn('PRIVATE_DATABASE_DETAILS', json.dumps(records))
            self.assertIsNone(diag.flow_id.get())
        finally:
            diag.current.reset(token)

    async def test_concurrent_background_tasks_have_distinct_flow_ids(self):
        @diag.traced_payment_proof
        async def work():
            await asyncio.sleep(0)
            diag.emit('test')
        with patch.object(diag, 'logger') as logger:
            await asyncio.gather(work(), work())
        self.assertEqual(len({r['flow_id'] for r in self.records(logger)}), 2)

    async def test_non_2xx_and_semantic_failure_have_safe_terminal_status(self):
        for status, body in [(503, {'secret': 'PRIVATE'}), (200, {'success': False})]:
            network = AsyncMock()
            network.__aenter__.return_value.post.return_value = httpx.Response(status, json=body)
            with patch.object(client.config, 'DID_OUTAGE_BYPASS_ENABLED', False, create=True), \
                 patch.object(client.config, 'DID_SERVICE_URL', 'https://synthetic.invalid'), \
                 patch.object(client.config, 'DID_AUTH_TOKEN', 'PRIVATE'), \
                 patch.object(client.httpx, 'AsyncClient', return_value=network), \
                 patch.object(diag, 'logger') as logger:
                result = await client.create_authledger_contract({'secret': 'PRIVATE'})
            self.assertEqual(result, (status, body))
            terminal = self.records(logger)[-1]
            self.assertEqual(terminal['status'], status)
            self.assertFalse(terminal['succeeded'])
            self.assertNotIn('PRIVATE', json.dumps(self.records(logger)))
            network.__aenter__.return_value.post.assert_awaited_once()

    async def test_httpcore_actual_trace_distinguishes_header_wait(self):
        accepted = 0
        handlers = set()
        release = asyncio.Event()
        async def serve(reader, writer):
            nonlocal accepted
            accepted += 1
            handlers.add(asyncio.current_task())
            try:
                await reader.readuntil(b'\r\n\r\n')
                await release.wait()
            finally:
                writer.close()
                await writer.wait_closed()
        local_client = partial(httpx.AsyncClient, trust_env=False)
        server = await asyncio.start_server(serve, '127.0.0.1', 0)
        port = server.sockets[0].getsockname()[1]
        try:
            with patch.object(client.config, 'DID_OUTAGE_BYPASS_ENABLED', False, create=True), \
                 patch.object(client.config, 'DID_SERVICE_URL', f'http://127.0.0.1:{port}'), \
                 patch.object(client.config, 'DID_AUTH_TOKEN', 'SYNTHETIC'), \
                 patch.object(client.httpx, 'AsyncClient', local_client), \
                 patch.object(diag, 'logger') as logger:
                status, body = await client.create_authledger_contract({'synthetic': True}, timeout=0.05)
            self.assertEqual(status, -1)
            self.assertEqual(body['code'], 'DID_TIMEOUT')
            terminal = self.records(logger)[-1]
            self.assertEqual(terminal['error_type'], 'ReadTimeout')
            self.assertTrue(terminal['request_body_sent'])
            self.assertEqual(terminal['pending_stages'], ['http11.receive_response_headers'])
            self.assertEqual(accepted, 1)
        finally:
            release.set()
            server.close()
            await server.wait_closed()
            await asyncio.gather(*handlers)

    async def test_body_timeout_is_distinct_from_header_timeout(self):
        with patch.object(diag, 'logger') as logger:
            trace = diag.AuthledgerTrace('contract', 30)
            await trace.trace('http11.receive_response_headers.complete', {})
            await trace.trace('http11.receive_response_body.started', {})
            trace.finish(exc=httpx.ReadTimeout('private'))
        last = self.records(logger)[-1]
        self.assertTrue(last['response_headers_received'])
        self.assertEqual(last['pending_stages'], ['http11.receive_response_body'])

    async def test_connect_timeout_does_not_claim_request_was_sent(self):
        with patch.object(diag, 'logger') as logger:
            trace = diag.AuthledgerTrace('contract', 30)
            await trace.trace('connection.connect_tcp.started', {})
            trace.finish(exc=httpx.ConnectTimeout('private'))
        last = self.records(logger)[-1]
        self.assertFalse(last['request_body_sent'])
        self.assertEqual(last['pending_stages'], ['connection.connect_tcp'])

    async def test_cancellation_is_logged_and_reraised_without_retry(self):
        network = AsyncMock()
        post = network.__aenter__.return_value.post
        post.side_effect = asyncio.CancelledError('PRIVATE')
        with patch.object(client.config, 'DID_OUTAGE_BYPASS_ENABLED', False, create=True), \
             patch.object(client.config, 'DID_SERVICE_URL', 'https://synthetic.invalid'), \
             patch.object(client.config, 'DID_AUTH_TOKEN', 'PRIVATE'), \
             patch.object(client.httpx, 'AsyncClient', return_value=network), \
             patch.object(diag, 'logger') as logger:
            with self.assertRaises(asyncio.CancelledError):
                await client.create_authledger_contract({})
        post.assert_awaited_once()
        self.assertEqual(self.records(logger)[-1]['error_type'], 'CancelledError')
        self.assertNotIn('PRIVATE', json.dumps(self.records(logger)))
