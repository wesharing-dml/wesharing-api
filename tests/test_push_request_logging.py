import copy
import json
import unittest

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.middlewares.request_logging import RequestLoggingMiddleware, _sanitize_body

FCM = 'synthetic-fixture-fcm-value-never-production'
AUTH = 'synthetic-fixture-auth-value-never-production'
LOG = 'app.middlewares.request_logging'


class PushRequestLoggingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = FastAPI(); self.app.add_middleware(RequestLoggingMiddleware)
        self.received = []
        async def endpoint(request: Request):
            raw = await request.body(); self.received.append(raw)
            mode = request.query_params.get('mode')
            if mode == 'exception':
                raise RuntimeError('synthetic SQL parameters: '+FCM)
            if mode == 'server_error':
                return JSONResponse({'error':'synthetic SQL parameters: '+FCM,'content':FCM},status_code=500)
            return JSONResponse({'ok':True})
        for path in ['/api/notifications/push-token','/api/notifications/push-token/','/ordinary','/api/users/oauth/google']:
            self.app.add_api_route(path,endpoint,methods=['POST'])
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://fixture')

    async def asyncTearDown(self):await self.client.aclose()

    async def test_nested_case_insensitive_fields_masked_without_changing_request(self):
        body={'fcm_token':FCM,'platform':'ANDROID','device_metadata':{'FCM_TOKEN':FCM,'items':[{'fcm_token':FCM},{'access_token':AUTH,'normal':'unchanged'}]}}
        original=copy.deepcopy(body)
        with self.assertLogs(LOG,level='INFO') as capture:
            response=await self.client.post('/api/notifications/push-token',json=body)
        output='\n'.join(capture.output)
        self.assertEqual(response.status_code,200);self.assertNotIn(FCM,output);self.assertNotIn(AUTH,output)
        self.assertIn('omitted',output);self.assertNotIn('ANDROID',output);self.assertNotIn('unchanged',output)
        self.assertEqual(json.loads(self.received[-1]),original);self.assertEqual(body,original)

    async def test_existing_auth_fields_and_nested_lists_still_masked(self):
        body=[{'access_token':AUTH,'refresh_token':AUTH,'authorization':AUTH,'password':AUTH,'fcm_token':FCM},[{'identity_token':AUTH,'Fcm_Token':FCM}]]
        original=copy.deepcopy(body);masked=_sanitize_body(body)
        self.assertNotIn(AUTH,json.dumps(masked));self.assertNotIn(FCM,json.dumps(masked));self.assertEqual(body,original)

    async def test_query_token_masked_and_other_query_metadata_kept(self):
        with self.assertLogs(LOG,level='INFO') as capture:
            response=await self.client.post('/api/notifications/push-token',params={'FCM_TOKEN':FCM,'access_token':AUTH,'platform':'ANDROID'},json={})
        output='\n'.join(capture.output);self.assertEqual(response.status_code,200)
        self.assertNotIn(FCM,output);self.assertNotIn(AUTH,output);self.assertNotIn('platform=ANDROID',output)

    async def test_malformed_json_not_logged_on_push_route_or_trailing_slash(self):
        body='{"fcm_token":"'+FCM+'"'
        for path in ['/api/notifications/push-token','/api/notifications/push-token/']:
            with self.assertLogs(LOG,level='INFO') as capture:
                response=await self.client.post(path,content=body,headers={'Content-Type':'application/json'})
            self.assertEqual(response.status_code,200);self.assertNotIn(FCM,'\n'.join(capture.output));self.assertEqual(self.received[-1],body.encode())

    async def test_exception_text_not_logged_and_exception_still_propagates(self):
        with self.assertLogs(LOG,level='INFO') as capture:
            with self.assertRaises(RuntimeError):
                await self.client.post('/api/notifications/push-token?mode=exception',json={'fcm_token':FCM})
        output='\n'.join(capture.output);self.assertNotIn(FCM,output);self.assertIn('RuntimeError',output);self.assertIn('status=exception',output)

    async def test_server_error_payload_not_logged_response_unchanged(self):
        with self.assertLogs(LOG,level='INFO') as capture:
            response=await self.client.post('/api/notifications/push-token?mode=server_error',json={'fcm_token':FCM})
        output='\n'.join(capture.output);self.assertNotIn(FCM,output);self.assertIn('status=500',output)
        self.assertEqual(response.status_code,500);self.assertEqual(response.json()['content'],FCM)

    async def test_oversized_body_omitted_and_still_readable_by_endpoint(self):
        body={'fcm_token':FCM,'padding':'x'*70000}
        with self.assertLogs(LOG,level='INFO') as capture:
            response=await self.client.post('/api/notifications/push-token',json=body)
        self.assertEqual(response.status_code,200);self.assertNotIn(FCM,'\n'.join(capture.output));self.assertIn('omitted','\n'.join(capture.output));self.assertEqual(json.loads(self.received[-1]),body)

    async def test_non_json_body_not_read_for_logging(self):
        with self.assertLogs(LOG,level='INFO') as capture:
            response=await self.client.post('/api/notifications/push-token',content=FCM,headers={'Content-Type':'application/octet-stream'})
        self.assertEqual(response.status_code,200);self.assertNotIn(FCM,'\n'.join(capture.output));self.assertEqual(self.received[-1],FCM.encode())

    async def test_other_route_exception_and_malformed_json_are_also_private(self):
        with self.assertLogs(LOG,level='INFO') as capture:
            with self.assertRaises(RuntimeError):await self.client.post('/ordinary?mode=exception',json={})
        self.assertNotIn(FCM,'\n'.join(capture.output))
        with self.assertLogs(LOG,level='INFO') as capture:
            await self.client.post('/ordinary',content='ordinary malformed fixture',headers={'Content-Type':'application/json'})
        self.assertNotIn('ordinary malformed fixture','\n'.join(capture.output))

    async def test_oauth_malformed_body_masking_unchanged(self):
        with self.assertLogs(LOG,level='INFO') as capture:
            response=await self.client.post('/api/users/oauth/google',content='{"access_token":"'+AUTH,headers={'Content-Type':'application/json'})
        self.assertEqual(response.status_code,200);self.assertNotIn(AUTH,'\n'.join(capture.output))


if __name__=='__main__':unittest.main()
