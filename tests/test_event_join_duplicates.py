"""Participation regression tests against disposable local PostgreSQL only."""
import asyncio
import unittest
import os
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from sqlalchemy import func, select, text

from tests import test_qr_onsite_participation as fixtures
from app.models.event_participants import EventParticipant
from app.routes import events as routes
from app.schemas.events import EventParticipationApplyRequest, EventParticipationCancelRequest


@unittest.skipUnless(os.getenv("QR_CHECKIN_TEST_DATABASE_URL"), "Requires disposable local PostgreSQL")
class EventJoinDuplicateTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.QrOnsiteParticipationTests.setUpClass.__func__)
    asyncTearDown = fixtures.QrOnsiteParticipationTests.asyncTearDown
    rows_count = fixtures.QrOnsiteParticipationTests.rows_count

    async def asyncSetUp(self):
        await fixtures.QrOnsiteParticipationTests.asyncSetUp(self)
        self.event.activity_start_at = datetime.utcnow() + timedelta(days=1)
        self.event.activity_end_at = self.event.activity_start_at + timedelta(hours=1)
        self.event.activity_date = self.event.activity_start_at.strftime('%Y-%m-%d')
        await self.db.commit()

        self.join_backend_pids = []

        async def sessions():
            async with self.sessions() as session:
                self.join_backend_pids.append((await session.execute(text("SELECT pg_backend_pid()"))).scalar_one())
                yield session

        self.enterContext(patch.object(routes, 'get_async_db', sessions))
        self.enterContext(patch.object(routes, 'assert_transaction_allowed', AsyncMock()))
        self.enterContext(patch.object(routes, '_enqueue_event_entry_notice_if_needed', AsyncMock()))
        self.enterContext(patch.object(routes, '_cancel_scheduled_event_entry_notice', AsyncMock()))
        self.enterContext(patch.object(routes, 'evaluate_award_and_notify_badges', AsyncMock()))
        self.enterContext(patch.object(routes, '_event_to_response', return_value='joined'))

    async def join(self, user=None, count=1):
        try:
            return await routes.join_event(self.event.id,
                EventParticipationApplyRequest(participant_count=count, agreed_event_policy=True),
                user_data={'user_id': (user or self.visitor).id}, db=self.db)
        except HTTPException as exc:
            return exc.detail['code']

    async def concurrent_join(self, first, second):
        # Hold the first real transaction after it acquires the event row lock.
        # Verify PostgreSQL blocks the second transaction before releasing it.
        acquired = asyncio.Event()
        release = asyncio.Event()

        async def hold_first(*args):
            if not acquired.is_set():
                acquired.set()
                await release.wait()

        async def wait_for_blocked_transaction():
            while True:
                if len(self.join_backend_pids) == 2:
                    blocked = (await self.db.execute(
                        text("SELECT :first = ANY(pg_blocking_pids(:pid))"),
                        {"pid": self.join_backend_pids[1], "first": self.join_backend_pids[0]},
                    )).scalar_one()
                    if blocked:
                        return
                await asyncio.sleep(0.01)

        tasks = []
        with patch.object(routes, 'assert_transaction_allowed', AsyncMock(side_effect=hold_first)):
            try:
                tasks.append(asyncio.create_task(first))
                await asyncio.wait_for(acquired.wait(), 5)
                tasks.append(asyncio.create_task(second))
                await asyncio.wait_for(wait_for_blocked_transaction(), 5)
            finally:
                release.set()
                if len(tasks) < 2:
                    second.close()
                outcomes = await asyncio.wait_for(asyncio.gather(*tasks), 10)
        self.assertEqual(len(set(self.join_backend_pids)), 2)
        return outcomes

    async def test_repeat_join_returns_conflict(self):
        self.assertEqual(await self.join(), 'joined')
        self.assertEqual(await self.join(), 'ALREADY_PARTICIPANT')
        self.assertEqual(await self.rows_count(EventParticipant), 1)
        self.assertEqual(self.push.await_count, 2)

    async def test_concurrent_same_user_join(self):
        outcomes = await self.concurrent_join(self.join(), self.join())
        self.assertCountEqual(outcomes, ['joined', 'ALREADY_PARTICIPANT'])
        self.assertEqual(await self.rows_count(EventParticipant), 1)
        self.assertEqual(self.push.await_count, 2)

    async def test_concurrent_users_cannot_overbook(self):
        outcomes = await self.concurrent_join(self.join(count=2), self.join(self.other, 2))
        self.assertCountEqual(outcomes, ['joined', 'EVENT_PARTICIPANT_LIMIT_EXCEEDED'])
        count = (await self.db.execute(select(func.sum(EventParticipant.participant_count)))).scalar_one()
        self.assertEqual(count, 2)

    async def test_cancel_and_rejoin_reuses_row(self):
        self.assertEqual(await self.join(), 'joined')
        row = (await self.db.execute(select(EventParticipant))).scalar_one()
        original_id = row.id
        await routes.cancel_my_event_participation(self.event.id,
            EventParticipationCancelRequest(cancel_reason='fixture'),
            user_data={'user_id': self.visitor.id}, db=self.db)
        self.assertEqual(await self.join(count=2), 'joined')
        await self.db.refresh(row)
        self.assertEqual((row.id, row.application_status, row.participant_count), (original_id, 'APPLIED', 2))
        self.assertEqual(await self.rows_count(EventParticipant), 1)

