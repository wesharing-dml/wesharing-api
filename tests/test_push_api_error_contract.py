import unittest
from unittest.mock import AsyncMock, patch
import httpx
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
with patch('dotenv.load_dotenv',return_value=False):
    import app.main
from app.config.db import get_async_db
from app.routes.notifications import router
from app.middlewares.request_logging import RequestLoggingMiddleware
from app.middlewares.auth import AuthMiddleware

class PushApiErrorContractTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db=AsyncMock()
        async def db():yield self.db
        self.app=FastAPI()
        self.app.include_router(router,prefix='/api')
        self.app.dependency_overrides[get_async_db]=db
        self.app.add_exception_handler(RequestValidationError,app.main.validation_exception_handler)
        self.app.add_exception_handler(HTTPException,app.main.http_exception_handler)
        self.app.add_middleware(RequestLoggingMiddleware)
        self.app.add_middleware(AuthMiddleware)
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://fixture')
    async def asyncTearDown(self):await self.client.aclose()
    async def test_malformed_json_existing_200_invalid_request_contract_and_masking(self):
        sentinel='synthetic-malformed-fcm-contract-fixture'
        with self.assertLogs('app.middlewares.request_logging',level='INFO') as capture:
            r=await self.client.post('/api/notifications/push-token',content='{"fcm_token":"'+sentinel+'"',headers={'Content-Type':'application/json'})
        self.assertEqual(r.status_code,200)
        self.assertFalse(r.json()['success'])
        self.assertEqual(r.json()['code'],'INVALID_REQUEST')
        self.assertNotIn(sentinel,'\n'.join(capture.output))
        self.db.execute.assert_not_awaited()
    async def test_existing_auth_errors_keep_401_through_real_middleware_and_handler(self):
        for headers,code in [({},'AUTH_REQUIRED'),({'Authorization':'Bearer synthetic-invalid-jwt-fixture'},'INVALID_TOKEN')]:
            r=await self.client.post('/api/notifications/push-token',headers=headers,json={'fcm_token':'synthetic-valid-json-fixture','platform':'ANDROID'})
            self.assertEqual(r.status_code,401)
            self.assertFalse(r.json()['success'])
            self.assertEqual(r.json()['code'],code)
        self.db.execute.assert_not_awaited()
