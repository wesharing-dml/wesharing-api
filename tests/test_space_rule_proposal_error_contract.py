"""Synthetic HTTP contract: a DB failure must not resemble a valid empty list."""
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from asyncpg.exceptions import DeadlockDetectedError
from fastapi import FastAPI
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException

from app.main import http_exception_handler
from app.routes import spaces

PATH = '/api/spaces/me/rule-change/proposals'


class SpaceProposalErrorContractTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = AsyncMock()
        async def database():
            yield self.db
        self.enterContext(patch.object(spaces, 'get_async_db', database))
        self.logs = self.enterContext(patch.object(spaces.logger, 'error'))
        app = FastAPI()
        app.add_exception_handler(HTTPException, http_exception_handler)
        @app.get(PATH)
        async def proposals():
            return await spaces.get_my_space_rule_change_proposals(
                status='all', limit=50, offset=0, locale='ko', accept_language=None,
                user_data={'user_id': 1}, db=self.db)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://synthetic')

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_deadlock_returns_explicit_failure_without_partial_or_empty_items(self):
        sentinel = 'synthetic-sql-parameter-must-not-appear'
        self.db.execute.side_effect = DBAPIError('SELECT synthetic', {'synthetic': sentinel},
                                                DeadlockDetectedError('synthetic deadlock'), hide_parameters=True)
        response = await self.client.get(PATH)
        self.assertEqual(response.status_code, 200)  # existing public envelope contract
        payload = response.json()
        self.assertIs(payload['success'], False)
        self.assertTrue(payload['code'])
        self.assertNotIn('items', payload)
        self.assertNotIn('total_count', payload)
        self.assertNotIn(sentinel, response.text)
        self.db.commit.assert_not_awaited()
        self.assertEqual(self.logs.call_count, 2)  # same failure, two legacy log calls

    async def test_valid_empty_list_remains_distinguishable_from_failure(self):
        self.db.execute.return_value = Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=[]))))
        response = await self.client.get(PATH)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['items'], [])
        self.assertEqual(payload['total_count'], 0)
        self.assertEqual(payload['pending_count'], 0)
        self.assertIsNot(payload.get('success'), False)
        self.db.commit.assert_awaited_once()
        self.logs.assert_not_called()
