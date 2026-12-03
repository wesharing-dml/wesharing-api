"""Pool disconnect regression using only a dedicated local PostgreSQL fixture."""
import os
import time
import unittest

import psycopg2
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import db

ENABLED = os.environ.get('DB_RECOVERY_FIXTURE') == '1'


def guard():
    for engine in [db.engine, db.async_engine]:
        assert engine.url.host == '127.0.0.1'
        assert engine.url.port == 15511
        assert engine.url.database == 'dml_connection_recovery_test'


def terminate_fixture_backend(pid):
    guard()
    connection = psycopg2.connect(db.engine.url.render_as_string(hide_password=False))
    connection.autocommit = True
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_terminate_backend(%s)', (pid,))
            assert cursor.fetchone()[0]
            deadline = time.monotonic()+3
            while time.monotonic()<deadline:
                cursor.execute('SELECT count(*) FROM pg_stat_activity WHERE pid=%s', (pid,))
                if cursor.fetchone()[0] == 0:
                    return
                time.sleep(.01)
            raise AssertionError('Fixture backend did not stop')
    finally:
        connection.close()


@unittest.skipUnless(ENABLED, 'Requires dedicated local DB_RECOVERY_FIXTURE')
class SyncConnectionRecoveryTests(unittest.TestCase):
    def setUp(self):
        guard()
        db.engine.dispose()

    def tearDown(self):
        db.engine.dispose()

    def test_old_pool_without_pre_ping_reproduces_first_request_failure(self):
        engine = create_engine(db.engine.url, pool_pre_ping=False)
        try:
            with engine.connect() as conn:
                pid = conn.execute(text('SELECT pg_backend_pid()')).scalar_one()
            terminate_fixture_backend(pid)
            with self.assertRaises(DBAPIError):
                with engine.connect() as conn:
                    conn.execute(text('SELECT 1'))
        finally:
            engine.dispose()

    def test_actual_sync_engine_replaces_dead_idle_connection_before_query(self):
        self.assertTrue(db.engine.pool._pre_ping)
        with db.engine.connect() as conn:
            pid = conn.execute(text('SELECT pg_backend_pid()')).scalar_one()
        terminate_fixture_backend(pid)
        with db.engine.connect() as conn:
            replacement = conn.execute(text('SELECT pg_backend_pid()')).scalar_one()
            self.assertNotEqual(replacement, pid)
            self.assertEqual(conn.execute(text('SELECT CAST(:value AS integer)'), {'value': 123}).scalar_one(), 123)


@unittest.skipUnless(ENABLED, 'Requires dedicated local DB_RECOVERY_FIXTURE')
class AsyncConnectionRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        guard()
        await db.async_engine.dispose()
        async with db.async_engine.begin() as conn:
            await conn.execute(text('CREATE TABLE IF NOT EXISTS disconnect_fixture(marker text)'))
            await conn.execute(text('DELETE FROM disconnect_fixture'))

    async def asyncTearDown(self):
        await db.async_engine.dispose()

    async def test_old_async_pool_without_pre_ping_reproduces_closed_connection(self):
        engine = create_async_engine(db.async_engine.url, pool_pre_ping=False)
        try:
            async with engine.connect() as conn:
                pid = (await conn.execute(text('SELECT pg_backend_pid()'))).scalar_one()
            terminate_fixture_backend(pid)
            with self.assertRaises(DBAPIError):
                async with engine.connect() as conn:
                    await conn.execute(text('SELECT 1'))
        finally:
            await engine.dispose()

    async def test_actual_async_engine_replaces_dead_idle_connection_before_query(self):
        self.assertTrue(db.async_engine.pool._pre_ping)
        async with db.async_engine.connect() as conn:
            pid = (await conn.execute(text('SELECT pg_backend_pid()'))).scalar_one()
        terminate_fixture_backend(pid)
        async with db.async_engine.connect() as conn:
            replacement = (await conn.execute(text('SELECT pg_backend_pid()'))).scalar_one()
            self.assertNotEqual(replacement, pid)
            self.assertEqual((await conn.execute(text('SELECT CAST(:value AS integer)'), {'value': 123})).scalar_one(), 123)

    async def test_inflight_disconnect_propagates_and_never_replays_transaction(self):
        async with db.async_engine.connect() as conn:
            await conn.execute(text("INSERT INTO disconnect_fixture VALUES('uncommitted')"))
            pid = (await conn.execute(text('SELECT pg_backend_pid()'))).scalar_one()
            terminate_fixture_backend(pid)
            with self.assertRaises(DBAPIError):
                await conn.execute(text('SELECT 1'))
            await conn.rollback()
        async with db.async_engine.connect() as conn:
            self.assertEqual((await conn.execute(text('SELECT count(*) FROM disconnect_fixture'))).scalar_one(), 0)

    async def test_normal_transaction_commits_once_and_parameters_are_preserved(self):
        async with db.async_engine.begin() as conn:
            await conn.execute(text('INSERT INTO disconnect_fixture VALUES(:value)'), {'value':'synthetic'})
        async with db.async_engine.connect() as conn:
            self.assertEqual((await conn.execute(text('SELECT count(*) FROM disconnect_fixture'))).scalar_one(), 1)
