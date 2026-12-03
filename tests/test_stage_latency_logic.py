"""Synthetic local-only checks for list hydration and nonblocking email sends."""
import asyncio
import os
import threading
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException
from sqlalchemy import event, text

import app.main  # noqa: F401
from app.config.db import DiagnosticAsyncSession
from app.services import request_diagnostics as diag
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.models.spaces import Space
from app.models.space_images import SpaceImage
from app.models.space_rule_sets import SpaceRuleSet
from app.routes import spaces, users
from app.schemas.users import SendVerificationEmailRequest
from tests import test_qr_onsite_participation as fixtures


@unittest.skipUnless(os.getenv('QR_CHECKIN_TEST_DATABASE_URL'), 'Requires disposable local PostgreSQL')
class SpaceListHydrationTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.QrOnsiteParticipationTests.setUpClass.__func__)
    asyncTearDown = fixtures.QrOnsiteParticipationTests.asyncTearDown

    async def asyncSetUp(self):
        await fixtures.QrOnsiteParticipationTests.asyncSetUp(self)
        self.sessions = async_sessionmaker(self.engine, class_=DiagnosticAsyncSession, expire_on_commit=False)
        self.space.deleted_at = datetime.utcnow()
        self.rows = []
        self.enterContext(patch.object(spaces, 'S3FileUtil', return_value=SimpleNamespace(
            generate_download_presigned_url=lambda key, **kwargs: f'https://example.invalid/{key}',
        )))
        coords = [{'lat': 0, 'lng': 0}, {'lat': '0', 'lng': '0.01'}, {'lat': 'bad', 'lng': 0}, None, {'lat': .02, 'lng': 0}, {'lat': 0, 'lng': .03}]
        infos = [{'purpose': ['미팅']}, {'activity_purposes': ['요리']}, {}, {'purposes': ['미팅', '요리']}, ['legacy'], {'purpose': ['파티']}]
        for i in range(6):
            row = Space(space_id=f'list-fixture-{i}', name=f'list-fixture-{i}', space_type=['실내', '야외', '옥상', '실내', '실내', '옥상·발코니'][i],
                address=f'fixture-{i}', owner_id=f'u_{self.owner.id}', status='completed',
                coordinate=coords[i], space_infos=infos[i], amenities=[{'주차': False}, {'pet': 'yes'}, {'parking': True}, {}, {}, {}][i],
                accessibility={'note': '반려동물 동반'} if i == 5 else {}, basic_amenities_quantity={'전원': 1} if i == 3 else {},
                sensors={}, rating=[1, 5, 3, 4, 0, 2][i], fee_policy='무료', fee_amount=0,
                created_at=datetime(2026, 1, 1) + timedelta(minutes=i))
            self.db.add(row)
            await self.db.flush()
            self.db.add(SpaceImage(space_id=row.id, type='image', key=f'fixture/{i}.png', sort=0))
            self.db.add(SpaceRuleSet(space_id=row.id, status='draft', is_active=True, admin_rules={'fixture': i}))
            self.rows.append(row)
        await self.db.commit()

    async def search(self, **params):
        async with self.sessions() as db:
            return await spaces._search_local_spaces_response(db, **{'q': None, 'limit': 100, 'offset': 0, **params})

    def indexes(self, response):
        return [int(item.name.rsplit('-', 1)[1]) for item in response.items]

    async def test_order_paging_count_and_response_details(self):
        response = await self.search(limit=2, offset=1)
        self.assertEqual(self.indexes(response), [4, 3])
        self.assertEqual((response.total_count, response.limit, response.offset), (6, 2, 1))
        self.assertTrue(response.items[0].assets)
        self.assertTrue(response.items[0].deep_link)
        self.assertEqual(self.indexes(await self.search(sort='recommended')), [1, 3, 2, 5, 0, 4])
        self.assertEqual(self.indexes(await self.search(q='fixture-1')), [1])
        self.assertEqual(self.indexes(await self.search(sort='created_desc')), [5, 4, 3, 2, 1, 0])

    async def test_legacy_type_purpose_and_amenity_filters(self):
        for params, expected in [({'space_type': 'rooftop'}, [5, 2]), ({'purpose': ['미팅']}, [4, 3, 2, 0]),
                ({'has_parking': True}, [2, 0]), ({'pet_friendly': True}, [5, 1]), ({'has_power_outlet': True}, [3]),
                ({'space_type': 'indoor', 'has_power_outlet': True}, [3])]:
            with self.subTest(params=params):
                self.assertEqual(self.indexes(await self.search(**params)), expected)

    async def test_distance_bounds_and_search_radius_contract(self):
        self.assertEqual(self.indexes(await self.search(bounds=(-.001, -.001, .021, .011))), [4, 1, 0])
        self.assertEqual(self.indexes(await self.search(latitude=0, longitude=0, distance_km=1.5)), [1, 0])
        response = await self.search(latitude=0, longitude=0, sort='distance_asc')
        self.assertEqual(self.indexes(response), [0, 1, 4, 5])
        self.assertAlmostEqual(response.items[1].distance_km, 1.11, places=2)
        # Existing contract disables radius filtering in keyword/purpose search.
        self.assertEqual(self.indexes(await self.search(latitude=0, longitude=0, distance_km=.1, purpose=['미팅'])), [4, 3, 2, 0])

    async def test_empty_page_and_no_matches(self):
        response = await self.search(offset=100)
        self.assertEqual((response.items, response.total_count, response.message), ([], 6, None))
        response = await self.search(q='no-such-fixture')
        self.assertEqual((response.items, response.total_count), ([], 0))
        self.assertIsNotNone(response.message)

    async def test_only_page_entities_and_relationships_are_hydrated(self):
        loaded = []
        def record(target, context):
            loaded.append(type(target).__name__)
        models = [Space, SpaceImage, SpaceRuleSet]
        for model in models:
            event.listen(model, 'load', record)
        try:
            await self.search(limit=2)
        finally:
            for model in models:
                event.remove(model, 'load', record)
        self.assertEqual({name: loaded.count(name) for name in ['Space', 'SpaceImage', 'SpaceRuleSet']}, {'Space': 2, 'SpaceImage': 2, 'SpaceRuleSet': 2})

    async def test_request_phases_distinguish_driver_orm_and_render(self):
        state = diag.new_state()
        token = diag.current.set(state)
        try:
            await self.search(limit=2)
        finally:
            diag.current.reset(token)
        self.assertEqual(state['phases']['db_execute']['count'], 2)
        for name in ['db_driver', 'space_scan', 'space_filter', 'space_hydrate', 'space_serialize']:
            self.assertIn(name, state['phases'])
        self.assertNotIn('statement', str(state))

    async def test_pool_wait_is_visible_in_execute_but_not_driver_time(self):
        engine = create_async_engine(os.environ['QR_CHECKIN_TEST_DATABASE_URL'], pool_size=1, max_overflow=0, hide_parameters=True)
        state = diag.new_state()
        token = diag.current.set(state)
        held = await engine.connect()
        sessions = async_sessionmaker(engine, class_=DiagnosticAsyncSession)
        try:
            async with sessions() as db:
                task = asyncio.create_task(db.execute(text('SELECT 1')))
                await asyncio.sleep(.05)
                self.assertFalse(task.done())
                self.assertEqual(engine.pool.checkedout(), 1)
                await held.close()
                self.assertEqual((await task).scalar_one(), 1)
            self.assertGreaterEqual(state['phases']['db_execute']['ms'], 45)
            self.assertLess(state['phases']['db_driver']['ms'], state['phases']['db_execute']['ms'] - 30)
        finally:
            await held.close()
            await engine.dispose()
            diag.current.reset(token)


class SpaceSearchFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_database_timeout_propagates(self):
        db = AsyncMock()
        db.execute.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            await spaces._search_local_spaces_response(db, q=None, limit=5, offset=0)

    async def test_cancelled_request_propagates(self):
        db = AsyncMock()
        db.execute.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await spaces._search_local_spaces_response(db, q=None, limit=5, offset=0)


class AsyncSigninEmailTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.session = AsyncMock()
        self.session.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=SimpleNamespace()))
        async def sessions():
            yield self.session
        self.enterContext(patch.object(users, 'get_async_db', sessions))
        self.enterContext(patch.object(users, '_is_stage_app_review_login', return_value=False))

    async def signin(self):
        return await users.signin(SendVerificationEmailRequest(request_type='SIGNIN_USER', email='synthetic@example.com'), locale=None, accept_language=None, db=self.session)

    async def test_slow_sender_does_not_block_event_loop(self):
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()
        def sender(*args):
            loop.call_soon_threadsafe(started.set)
            release.wait(1)
            return True
        with patch.object(users.EmailUtil, 'send_templated_email', side_effect=sender):
            task = asyncio.create_task(self.signin())
            try:
                await asyncio.wait_for(started.wait(), .5)
                self.assertFalse(task.done())
                await asyncio.wait_for(asyncio.sleep(.01), .2)
            finally:
                release.set()
            self.assertTrue((await task).success)
        self.session.commit.assert_awaited_once()

    async def test_provider_failure_and_exception_contract(self):
        with patch.object(users.EmailUtil, 'send_templated_email', return_value=False):
            self.assertFalse((await self.signin()).success)
        with patch.object(users.EmailUtil, 'send_templated_email', side_effect=TimeoutError()):
            with self.assertRaises(HTTPException) as caught:
                await self.signin()
            self.assertEqual(caught.exception.status_code, 500)

    async def test_request_timeout_and_cancellation_propagate(self):
        loop = asyncio.get_running_loop()
        started, release, finished = asyncio.Event(), threading.Event(), threading.Event()
        def sender(*args):
            loop.call_soon_threadsafe(started.set)
            release.wait(1)
            finished.set()
            return True
        with patch.object(users.EmailUtil, 'send_templated_email', side_effect=sender):
            task = asyncio.create_task(self.signin())
            try:
                await asyncio.wait_for(started.wait(), .5)
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(task, .01)
                self.assertTrue(task.cancelled())
            finally:
                release.set()
                await asyncio.to_thread(finished.wait, 1)

    async def test_signup_also_awaits_threaded_sender(self):
        self.session.execute.return_value.scalar_one_or_none.return_value = None
        with patch.object(users, 'run_in_threadpool', new_callable=AsyncMock, return_value=True) as send:
            response = await users.signup(SendVerificationEmailRequest(request_type='SIGNUP_USER', email='synthetic@example.com'), locale=None, accept_language=None, db=self.session)
            self.assertTrue(response.success)
            send.assert_awaited_once()
            self.assertEqual(send.call_args.args[0], users.EmailUtil.send_templated_email)
        self.session.commit.assert_awaited_once()

    async def test_stage_review_bypass_does_not_send_email(self):
        with patch.object(users, '_is_stage_app_review_login', return_value=True), patch.object(users.EmailUtil, 'send_templated_email') as sender:
            self.assertTrue((await self.signin()).success)
            sender.assert_not_called()
