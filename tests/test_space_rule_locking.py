"""Two-session lock regressions; only a disposable localhost database is allowed."""
import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import app.main  # register ORM relationships
from sqlalchemy import event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.models import Base
from app.models.spaces import Space
from app.models.space_rule_sets import SpaceRuleSet
from app.models.space_rule_set_histories import SpaceRuleSetHistory
from app.models.operating_history import OperatingOutbox, OperatingRuleProposal
from app.routes.spaces import _lock_rule_set_revision
from app.services import operating_history_service as service
from app.workers import rule_change_current_worker as worker

URL = os.getenv('SPACE_LOCK_TEST_DATABASE_URL')


@unittest.skipUnless(URL, 'requires disposable space_lock_test PostgreSQL')
class SpaceRuleLockTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = make_url(URL)
        if url.host not in {'127.0.0.1', 'localhost'} or url.database != 'space_lock_test':
            raise RuntimeError('Only disposable localhost space_lock_test is allowed')
        self.engine = create_async_engine(URL, hide_parameters=True)
        async with self.engine.begin() as conn:
            await conn.execute(text('CREATE EXTENSION IF NOT EXISTS pg_trgm'))
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(self.engine, expire_on_commit=False) as db:
            self.ids, self.rules = [], []
            for _ in range(2):
                space = Space(space_id=uuid4().hex, name='synthetic', space_type='indoor',
                              address='synthetic', owner_id='u_1', status='completed',
                              amenities={}, accessibility={}, sensors={}, rating=0)
                db.add(space)
                await db.flush()
                rule = SpaceRuleSet(space_id=space.id, status='completed', is_active=True,
                                    admin_rules={'food_policy_code': 'NO_FOOD_DRINK'})
                db.add(rule)
                await db.flush()
                self.ids.append(space.id)
                self.rules.append(rule.id)
            await db.commit()
        self.external = self.enterContext(patch('app.services.api_and_d_client.submit_rule_change_signal', new_callable=AsyncMock))
        self.push = self.enterContext(patch('app.services.push_notification_service.enqueue_push_notification', new_callable=AsyncMock))

    async def asyncTearDown(self):
        self.external.assert_not_awaited()
        self.push.assert_not_awaited()
        await self.engine.dispose()

    async def wait_for_lock(self, pid):
        async with self.engine.connect() as db:
            async with asyncio.timeout(6):
                while not await db.scalar(text("SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=:pid"), {'pid': pid}):
                    await asyncio.sleep(.02)

    async def test_old_rule_then_space_order_reproduces_40p01(self):
        """The pre-fix worker order versus the existing owner's space-first order."""
        async with AsyncSession(self.engine) as owner, AsyncSession(self.engine) as legacy:
            await owner.execute(select(Space.id).where(Space.id == self.ids[0]).with_for_update())
            await legacy.execute(select(SpaceRuleSet.id).where(SpaceRuleSet.id == self.rules[0]).with_for_update())
            pid = await owner.scalar(text('SELECT pg_backend_pid()'))

            async def acquire_rule():
                try:
                    await owner.execute(select(SpaceRuleSet.id).where(SpaceRuleSet.id == self.rules[0]).with_for_update())
                except DBAPIError as exc:
                    return getattr(exc.orig, 'sqlstate', None)
                finally:
                    await owner.rollback()

            pending = asyncio.create_task(acquire_rule())
            await self.wait_for_lock(pid)
            try:
                await legacy.execute(select(Space.id).where(Space.id == self.ids[0]).with_for_update())
                state = None
            except DBAPIError as exc:
                state = getattr(exc.orig, 'sqlstate', None)
            finally:
                await legacy.rollback()
            states = [state, await asyncio.wait_for(pending, 8)]
            self.assertIn('40P01', states)

    async def test_owner_and_actual_load_space_serialize_and_reload_rules(self):
        async with AsyncSession(self.engine, expire_on_commit=False) as owner, AsyncSession(self.engine, expire_on_commit=False) as reader:
            await owner.execute(select(Space.id).where(Space.id == self.ids[0]).with_for_update())
            rule = await owner.get(SpaceRuleSet, self.rules[0])
            pid = await reader.scalar(text('SELECT pg_backend_pid()'))
            pending = asyncio.create_task(service.load_space(reader, self.ids[0], lock=True))
            await self.wait_for_lock(pid)
            try:
                async with asyncio.timeout(6):
                    await _lock_rule_set_revision(owner, rule.id)
                    rule.admin_rules = {'food_policy_code': 'MEALS_ALLOWED'}
                    await owner.commit()
                    _, current = await pending
                self.assertEqual(current.admin_rules['food_policy_code'], 'MEALS_ALLOWED')
            finally:
                await owner.rollback()
                await reader.rollback()
                if not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)

    async def test_revision_helper_waits_on_space_before_locking_rule(self):
        statements = []
        def capture(conn, cursor, statement, parameters, context, many):
            if 'FOR UPDATE' in statement:
                statements.append(statement)
        event.listen(self.engine.sync_engine, 'before_cursor_execute', capture)
        try:
            async with AsyncSession(self.engine) as db:
                await _lock_rule_set_revision(db, self.rules[0])
                await db.rollback()
        finally:
            event.remove(self.engine.sync_engine, 'before_cursor_execute', capture)
        self.assertIn('SELECT spaces.id', statements[0])
        self.assertIn('SELECT space_rule_sets.id', statements[1])

    async def test_old_opposite_space_batches_reproduce_40p01(self):
        async with AsyncSession(self.engine) as first, AsyncSession(self.engine) as second:
            await service.load_space(first, self.ids[0], lock=True)
            await service.load_space(second, self.ids[1], lock=True)
            pid = await first.scalar(text('SELECT pg_backend_pid()'))
            async def next_space():
                try:
                    await service.load_space(first, self.ids[1], lock=True)
                except DBAPIError as exc:
                    return getattr(exc.orig, 'sqlstate', None)
                finally:
                    await first.rollback()
            pending = asyncio.create_task(next_space())
            await self.wait_for_lock(pid)
            try:
                await service.load_space(second, self.ids[0], lock=True)
                state = None
            except DBAPIError as exc:
                state = getattr(exc.orig, 'sqlstate', None)
            finally:
                await second.rollback()
            self.assertIn('40P01', [state, await asyncio.wait_for(pending, 8)])

    async def test_sorted_actual_refresh_batches_complete_without_duplicates(self):
        first_locked, release_first, second_started = asyncio.Event(), asyncio.Event(), asyncio.Event()
        second_pid = []
        async def refresh(ids, first):
            async with AsyncSession(self.engine) as db:
                if not first:
                    second_pid.append(await db.scalar(text('SELECT pg_backend_pid()')))
                    second_started.set()
                for index, space_id in enumerate(sorted(ids)):
                    space, rule = await service.load_space(db, space_id, lock=True)
                    if first and index == 0:
                        first_locked.set()
                        await release_first.wait()
                    await service.refresh_proposals(db, space, rule)
                await db.commit()
        async with asyncio.timeout(10):
            first = asyncio.create_task(refresh(self.ids, True))
            await first_locked.wait()
            second = asyncio.create_task(refresh(list(reversed(self.ids)), False))
            try:
                await second_started.wait()
                await self.wait_for_lock(second_pid[0])
            finally:
                release_first.set()
            await asyncio.gather(first, second)
        async with AsyncSession(self.engine) as db:
            count = await db.scalar(select(func.count()).select_from(SpaceRuleSetHistory).where(SpaceRuleSetHistory.space_rule_set_id.in_(self.rules)))
            self.assertEqual(count, 2)  # one initial revision per rule, despite two refreshes
            self.assertEqual(await db.scalar(select(func.count()).select_from(OperatingOutbox)), 0)
            self.assertEqual(await db.scalar(select(func.count()).select_from(OperatingRuleProposal)), 0)

    async def test_batch_failure_rolls_back_every_space_and_revision(self):
        async with AsyncSession(self.engine) as db:
            with self.assertRaisesRegex(RuntimeError, 'synthetic failure'):
                async with db.begin():
                    for space_id in sorted(self.ids):
                        space, rule = await service.load_space(db, space_id, lock=True)
                        await service.refresh_proposals(db, space, rule)
                        rule.admin_rules = {'food_policy_code': 'MEALS_ALLOWED'}
                    await db.flush()
                    raise RuntimeError('synthetic failure')
        async with AsyncSession(self.engine) as db:
            rules = (await db.scalars(select(SpaceRuleSet).where(SpaceRuleSet.id.in_(self.rules)))).all()
            self.assertTrue(all(r.admin_rules['food_policy_code'] == 'NO_FOOD_DRINK' for r in rules))
            self.assertEqual(await db.scalar(select(func.count()).select_from(SpaceRuleSetHistory).where(SpaceRuleSetHistory.space_rule_set_id.in_(self.rules))), 0)

    async def test_worker_keeps_batch_atomic_and_fetches_once_before_locks(self):
        order = []
        async def fetch(db, batch):
            order.append(('fetch', [s.id for s in batch]))
            return []
        async def refresh(db, space, rule):
            space, rule = await service.load_space(db, space.id, lock=True)
            order.append(('lock', space.id))
            rule.admin_rules = {'food_policy_code': 'MEALS_ALLOWED'}
            await db.flush()
            if len([x for x in order if x[0] == 'lock']) == 2:
                raise RuntimeError('synthetic failure')
        # The most recent two spaces are this test's fixtures, as in production selection.
        with patch.object(worker, 'AsyncSessionLocal', lambda: AsyncSession(self.engine, expire_on_commit=False)), \
             patch.object(worker, 'purge_expired', new_callable=AsyncMock), \
             patch.object(worker, 'process_outbox', new_callable=AsyncMock), \
             patch.object(worker, 'fetch_and_store_current_for_spaces', side_effect=fetch) as external, \
             patch.object(worker, 'refresh_proposals', side_effect=refresh), \
             patch.object(worker.app_config, 'SLM_API_URL', 'https://synthetic.invalid'):
            task = worker.RuleChangeCurrentWorker(worker.WorkerConfig(300, 50, 2, True))
            with self.assertRaisesRegex(RuntimeError, 'synthetic failure'):
                await task.run_once()
            external.assert_awaited_once()
        self.assertEqual(order[0][0], 'fetch')
        locks = [x[1] for x in order if x[0] == 'lock']
        self.assertEqual(locks, sorted(locks))
        async with AsyncSession(self.engine) as db:
            rules = (await db.scalars(select(SpaceRuleSet).where(SpaceRuleSet.id.in_(self.rules)))).all()
            self.assertTrue(all(r.admin_rules['food_policy_code'] == 'NO_FOOD_DRINK' for r in rules))

    async def test_owner_list_refreshes_spaces_in_the_same_order(self):
        from app.routes import spaces as routes
        seen = []
        real_refresh = service.refresh_proposals
        async with AsyncSession(self.engine, expire_on_commit=False) as db:
            async def database():
                yield db
            async def refresh(session, space, rule):
                seen.append(space.id)
                return await real_refresh(session, space, rule)
            with patch.object(routes, 'get_async_db', database), \
                 patch.object(routes, '_load_rule_change_deliberations', new_callable=AsyncMock, return_value=[]), \
                 patch.object(routes, '_load_apind_rule_change_proposals', new_callable=AsyncMock, return_value=[]), \
                 patch.object(service, 'refresh_proposals', wraps=refresh):
                # Preserve the real implementation while observing route lock acquisition order.
                await routes.get_my_space_rule_change_proposals(status='all', limit=50, offset=0,
                    locale='ko', accept_language=None, user_data={'user_id': 1}, db=db)
        self.assertGreaterEqual(len(seen), 2)
        self.assertEqual(seen, sorted(seen))
