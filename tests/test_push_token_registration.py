"""Real PostgreSQL regression tests, restricted to a dedicated local fixture DB."""
import asyncio
from datetime import datetime, timedelta, timezone
import os
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx
import jwt
import psycopg2
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

with patch("dotenv.load_dotenv", return_value=False):
    import app.main  # Load model mappings without reading the real .env file.
from app.config.db import get_async_db
from app.models.user_push_tokens import UserPushToken
from app.routes import notifications, users

TEST_URL = os.environ.get('PUSH_REGISTRATION_TEST_URL', '')
TEST_KEY = 'synthetic-test-jwt-signing-key-not-production'


@unittest.skipUnless(TEST_URL, 'Set PUSH_REGISTRATION_TEST_URL to the dedicated local fixture DB')
class PushRegistrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        parsed = urlsplit(TEST_URL)
        self.assertIn(parsed.hostname, {'127.0.0.1', 'localhost'})
        self.assertEqual(parsed.port, 15499)
        self.assertEqual(parsed.path, '/dml_push_registration_test')
        with psycopg2.connect(TEST_URL) as conn, conn.cursor() as cursor:
            cursor.execute('DROP SCHEMA public CASCADE; CREATE SCHEMA public')
            cursor.execute('''
                CREATE TABLE users(id integer PRIMARY KEY, deleted_at timestamp);
                INSERT INTO users VALUES (1,NULL),(2,NULL),(3,now());
                CREATE TABLE user_push_tokens(
                    id serial PRIMARY KEY, user_id integer NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    fcm_token text NOT NULL UNIQUE, platform varchar(20) NOT NULL,
                    device_id varchar(100), app_version varchar(50), is_active boolean NOT NULL DEFAULT true,
                    last_seen_at timestamp NOT NULL DEFAULT now(), device_metadata jsonb,
                    created_at timestamp DEFAULT now(), updated_at timestamp DEFAULT now(), deleted_at timestamp
                );
            ''')
        self.engine = create_async_engine(TEST_URL.replace('postgresql://', 'postgresql+asyncpg://'), poolclass=NullPool)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.app = FastAPI(); self.app.include_router(notifications.router, prefix='/api')
        async def db():
            async with self.sessions() as session:
                yield session
        self.app.dependency_overrides[get_async_db] = db
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://fixture')
        self.key_patch = patch.object(users, 'JWT_SECRET_KEY', TEST_KEY); self.key_patch.start()

    async def asyncTearDown(self):
        self.key_patch.stop(); await self.client.aclose(); await self.engine.dispose()

    def headers(self, subject=1, *, key=TEST_KEY, expired=False):
        payload = {'iss':'PTC','aud':'PTC','user_id':subject,'exp':datetime.now(timezone.utc)+timedelta(seconds=-60 if expired else 60)}
        return {'Authorization':'Bearer '+jwt.encode(payload,key,algorithm='HS256')}

    async def register(self, subject=1, **fields):
        return await self.client.post('/api/notifications/push-token',headers=self.headers(subject),json={'fcm_token':'synthetic-fixture-fcm','platform':'ANDROID',**fields})

    async def scalar(self, sql):
        async with self.sessions() as db:
            return (await db.execute(text(sql))).scalar_one()

    async def test_missing_user_is_existing_invalid_token_401_without_write(self):
        response = await self.register(999)
        self.assertEqual(response.status_code,401)
        self.assertEqual(response.json()['detail'],{'code':'INVALID_TOKEN','content':'Invalid token'})
        self.assertEqual(await self.scalar('SELECT count(*) FROM user_push_tokens'),0)

    async def test_deleted_user_cannot_reassign_existing_device(self):
        self.assertEqual((await self.register(2)).status_code,200)
        self.assertEqual((await self.register(3)).status_code,401)
        self.assertEqual(await self.scalar('SELECT user_id FROM user_push_tokens'),2)

    async def test_valid_insert_and_update_keep_success_contract(self):
        first = await self.register(1,device_id='synthetic-device',app_version='fixture')
        self.assertEqual(first.status_code,200)
        self.assertEqual(set(first.json()),{'id','user_id','platform','device_id','is_active','app_version','last_seen_at','created_at','updated_at'})
        self.assertNotIn('fcm_token',first.json())
        second = await self.register(2,app_version='fixture-next')
        self.assertEqual(second.status_code,200)
        self.assertEqual(second.json()['id'],first.json()['id'])
        self.assertEqual(second.json()['user_id'],2)
        self.assertEqual(await self.scalar('SELECT count(*) FROM user_push_tokens'),1)

    async def test_authentication_signature_expiry_and_missing_header_unchanged(self):
        for headers,code in [({},'AUTH_REQUIRED'),(self.headers(key='different-synthetic-key-for-invalid-signature'),'INVALID_TOKEN'),(self.headers(expired=True),'TOKEN_EXPIRED')]:
            response=await self.client.post('/api/notifications/push-token',headers=headers,json={'fcm_token':'synthetic-fixture-fcm','platform':'ANDROID'})
            self.assertEqual(response.status_code,401);self.assertEqual(response.json()['detail']['code'],code)
        self.assertEqual(await self.scalar('SELECT count(*) FROM user_push_tokens'),0)

    async def test_invalid_subject_claims_do_not_reach_registration(self):
        for subject in [None,True,0,-1,'1',1.5]:
            self.assertEqual((await self.register(subject)).status_code,401)
        self.assertEqual(await self.scalar('SELECT count(*) FROM user_push_tokens'),0)

    async def test_known_fk_driver_error_rolls_back_and_returns_401(self):
        async with self.sessions() as db:
            await db.execute(text('''
                CREATE FUNCTION fixture_delete_user() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN DELETE FROM users WHERE id=NEW.user_id; RETURN NEW; END $$
            '''));
            await db.execute(text('''CREATE TRIGGER fixture_delete_user BEFORE INSERT ON user_push_tokens
                FOR EACH ROW EXECUTE FUNCTION fixture_delete_user();
            '''));await db.commit()
        response = await self.register()
        self.assertEqual(response.status_code,401)
        self.assertEqual(response.json()['detail']['code'],'INVALID_TOKEN')
        self.assertEqual(await self.scalar('SELECT count(*) FROM user_push_tokens'),0)
        self.assertEqual(await self.scalar('SELECT count(*) FROM users WHERE id=1'),1)

    async def test_other_foreign_key_error_is_not_hidden(self):
        async with self.sessions() as db:
            await db.execute(text('CREATE TABLE fixture_devices(id varchar(100) PRIMARY KEY)'))
            await db.execute(text('ALTER TABLE user_push_tokens ADD CONSTRAINT fixture_device_fk FOREIGN KEY(device_id) REFERENCES fixture_devices(id)'));await db.commit()
        with self.assertRaises(IntegrityError) as caught:
            await self.register(device_id='missing-synthetic-device')
        self.assertFalse(notifications._is_push_token_user_fk_error(caught.exception))
        self.assertEqual(await self.scalar('SELECT count(*) FROM user_push_tokens'),0)

    async def test_unique_constraint_error_is_not_hidden(self):
        async with self.sessions() as db:
            await db.execute(text("INSERT INTO user_push_tokens(user_id,fcm_token,platform,deleted_at) VALUES(1,'synthetic-fixture-fcm','ANDROID',now())"));await db.commit()
        with self.assertRaises(IntegrityError) as caught:
            await self.register()
        self.assertFalse(notifications._is_push_token_user_fk_error(caught.exception))
        self.assertEqual(await self.scalar('SELECT count(*) FROM user_push_tokens'),1)

    async def test_unrelated_database_failure_is_not_hidden(self):
        with patch.object(AsyncSession,'commit',side_effect=OperationalError('synthetic failure',{},RuntimeError('fixture DB unavailable'))):
            with self.assertRaises(OperationalError):await self.register()
        self.assertEqual(await self.scalar('SELECT count(*) FROM user_push_tokens'),0)

    async def test_hard_delete_before_user_lock_returns_401(self):
        async with self.sessions() as deleting:
            await deleting.execute(text('DELETE FROM users WHERE id=1'))
            registration=asyncio.create_task(self.register())
            await asyncio.sleep(.1);self.assertFalse(registration.done())
            await deleting.commit()
            response=await asyncio.wait_for(registration,2)
        self.assertEqual(response.status_code,401)
        self.assertEqual(await self.scalar('SELECT count(*) FROM user_push_tokens'),0)

    async def test_soft_delete_waits_until_registration_finishes(self):
        locked=asyncio.Event();proceed=asyncio.Event();delete_started=asyncio.Event()
        class PausedSession(AsyncSession):
            async def execute(self,statement,*args,**kwargs):
                descriptions=getattr(statement,'column_descriptions',[])
                if descriptions and descriptions[0].get('entity') is UserPushToken:
                    locked.set();await proceed.wait()
                return await super().execute(statement,*args,**kwargs)
        paused=async_sessionmaker(self.engine,class_=PausedSession,expire_on_commit=False)
        async def db_override():
            async with paused() as db:yield db
        self.app.dependency_overrides[get_async_db]=db_override
        async def delete():
            async with self.sessions() as db:
                await db.execute(text('SELECT 1'));delete_started.set()
                await db.execute(text('UPDATE users SET deleted_at=now() WHERE id=1'));await db.commit()
        registration=asyncio.create_task(self.register())
        await asyncio.wait_for(locked.wait(),2)
        deletion=asyncio.create_task(delete());await asyncio.wait_for(delete_started.wait(),2)
        await asyncio.sleep(.1);self.assertFalse(deletion.done())
        proceed.set();response=await asyncio.wait_for(registration,2);await asyncio.wait_for(deletion,2)
        self.assertEqual(response.status_code,200)
        self.assertTrue(await self.scalar('SELECT deleted_at IS NOT NULL FROM users WHERE id=1'))
        self.assertEqual((await self.register()).status_code,401)


if __name__ == '__main__':unittest.main()
