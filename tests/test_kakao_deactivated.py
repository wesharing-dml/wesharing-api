"""Synthetic-only regression tests. Set KAKAO_FIXTURE_URL to the isolated local fixture.
Never points at dev/stage; PostgreSQL tests enforce the exact loopback URL before schema setup.
"""
import os,unittest
from datetime import datetime,timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
import httpx
from sqlalchemy import text,select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from sqlalchemy.pool import NullPool
from fastapi import FastAPI
with patch('dotenv.load_dotenv',return_value=False):
 import app.main  # noqa: F401 -- register the application's ORM relationships
from app.routes import users
from app.models.users import User
from app.schemas.users import UserStatus,KakaoLoginRequest
from app.services.kakao_oauth_service import KakaoOAuthIdentity,KakaoOAuthError
from app.services.social_oauth import OAuthIdentity,OAuthProviderError
from app.config.db import get_async_db

URL=os.environ.get('KAKAO_FIXTURE_URL','')
@unittest.skipUnless(URL,'Set KAKAO_FIXTURE_URL to the disposable local PostgreSQL fixture')
class KakaoDeactivatedTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.assertEqual(URL,'postgresql+asyncpg://postgres@127.0.0.1:15499/dml_kakao_test')
  self.engine=create_async_engine(URL,poolclass=NullPool,hide_parameters=True)
  async with self.engine.begin() as c:
   await c.execute(text('DROP SCHEMA public CASCADE'))
   await c.execute(text('CREATE SCHEMA public'))
   await c.run_sync(User.__table__.create)
  self.sessions=async_sessionmaker(self.engine,expire_on_commit=False)
  self.db=self.sessions();self.identity=KakaoOAuthIdentity('synthetic-kakao-id','fixture@example.invalid')
 async def asyncTearDown(self):await self.db.close();await self.engine.dispose()
 async def fixture(self,*,deleted=False,kakao=True,email='fixture@example.invalid',status=UserStatus.USER_INFO_PENDING):
  u=User(email=email,kakao_account_id=self.identity.account_id if kakao else None,status=status,deleted_at=datetime.utcnow()-timedelta(days=2) if deleted else None)
  self.db.add(u);await self.db.commit();return u
 async def count(self):return (await self.db.execute(text('SELECT count(*) FROM users'))).scalar_one()
 async def test_unguarded_deleted_id_insert_reproduces_incident_constraint(self):
  await self.db.execute(text('DROP INDEX ix_users_kakao_account_id'))
  await self.db.execute(text('CREATE UNIQUE INDEX ix_users_kakao_account_id ON users(kakao_account_id)'))
  await self.db.commit()
  await self.fixture(deleted=True)
  self.assertIsNone((await self.db.execute(select(User.id).where(User.kakao_account_id==self.identity.account_id,User.deleted_at.is_(None)))).scalar_one_or_none())
  self.assertIsNone((await self.db.execute(select(User.id).where(User.email==self.identity.email,User.deleted_at.is_(None)))).scalar_one_or_none())
  self.db.add(User(email=self.identity.email,kakao_account_id=self.identity.account_id,status=UserStatus.USER_INFO_PENDING))
  with self.assertRaises(IntegrityError) as caught:await self.db.flush()
  self.assertEqual(users._integrity_constraint_name(caught.exception),'ix_users_kakao_account_id')
  await self.db.rollback();self.assertEqual(await self.count(),1)
 async def test_deleted_identity_rejoins_new_user_and_preserves_old_row(self):
  prior=await self.fixture(deleted=True);old_id=prior.id;deleted_at=prior.deleted_at
  new,is_new=await users._find_or_create_kakao_user(self.db,self.identity);await self.db.commit()
  self.assertTrue(is_new);self.assertNotEqual(new.id,old_id);self.assertEqual(new.status,UserStatus.USER_INFO_PENDING)
  self.assertIsNone(new.did_id);self.assertIsNone(new.did_signup_vc_type)
  row=await self.db.get(User,old_id);self.assertEqual(row.deleted_at,deleted_at);self.assertEqual(row.kakao_account_id,self.identity.account_id);self.assertEqual(await self.count(),2)
 async def test_deleted_identity_cannot_attach_to_other_active_email_account(self):
  await self.fixture(deleted=True,email='prior@example.invalid');other=await self.fixture(kakao=False)
  with self.assertRaises(KakaoOAuthError) as caught:await users._find_or_create_kakao_user(self.db,self.identity)
  self.assertEqual(caught.exception.code,'KAKAO_EMAIL_ACCOUNT_CONFLICT');self.assertIsNone(other.kakao_account_id);self.assertEqual(await self.count(),2)
 async def test_active_existing_account_reused(self):
  prior=await self.fixture(status=UserStatus.ACTIVE);u,new=await users._find_or_create_kakao_user(self.db,self.identity)
  self.assertEqual(u.id,prior.id);self.assertFalse(new);self.assertEqual(await self.count(),1)
 async def test_new_account_still_created(self):
  u,new=await users._find_or_create_kakao_user(self.db,self.identity);self.assertTrue(new);self.assertEqual(u.status,UserStatus.USER_INFO_PENDING);self.assertEqual(await self.count(),1)
 async def test_existing_email_link_policy_unchanged(self):
  prior=await self.fixture(kakao=False,status=UserStatus.EMAIL_PENDING);u,new=await users._find_or_create_kakao_user(self.db,self.identity)
  self.assertFalse(new);self.assertEqual(u.id,prior.id);self.assertEqual(u.kakao_account_id,self.identity.account_id);self.assertEqual(u.status,UserStatus.USER_INFO_PENDING)
 async def test_blocked_account_is_not_unblocked(self):
  await self.fixture(status=UserStatus.BLOCKED)
  with self.assertRaises(KakaoOAuthError) as caught:await users._find_or_create_kakao_user(self.db,self.identity)
  self.assertEqual(caught.exception.code,'KAKAO_ACCOUNT_BLOCKED')
 async def test_email_mismatch_policy_unchanged(self):
  await self.fixture(email='different@example.invalid')
  with self.assertRaises(KakaoOAuthError) as caught:await users._find_or_create_kakao_user(self.db,self.identity)
  self.assertEqual(caught.exception.code,'KAKAO_ACCOUNT_EMAIL_MISMATCH')
 async def test_kakao_rejoin_http_success_uses_new_id_and_pending_onboarding(self):
  old=await self.fixture(deleted=True);old_id=old.id
  with patch.object(users,'get_kakao_identity_from_access_token',AsyncMock(return_value=self.identity)),patch.object(users,'generate_jwt_token',side_effect=lambda uid,*args:'synthetic-'+str(uid)):
   result=await users.login_with_kakao(KakaoLoginRequest(access_token='synthetic-provider-token'),'ko',None,self.db)
  self.assertTrue(result.success);self.assertTrue(result.is_new_user);self.assertTrue(result.profile_completion_required);self.assertNotEqual(result.token['access'],'synthetic-'+str(old_id));self.assertEqual(await self.count(),2)


 async def test_http_normal_login_success_contract_unchanged(self):
  await self.fixture()
  with patch.object(users,'get_kakao_identity_from_access_token',AsyncMock(return_value=self.identity)),patch.object(users,'_validate_active_user_signup_proof',AsyncMock(return_value=(None,None))),patch.object(users,'generate_jwt_token',return_value='synthetic-jwt-fixture'):
   result=await users.login_with_kakao(KakaoLoginRequest(access_token='synthetic-provider-token'),'ko',None,self.db)
  self.assertTrue(result.success);self.assertIsNone(result.error);self.assertEqual(set(result.token),{'access','refresh'});self.assertTrue(result.profile_completion_required);self.assertEqual(await self.count(),1)

 async def test_stage73_deployed_helper_reproduces_confirmed_unique_violation(self):
  await self.db.execute(text('DROP INDEX ix_users_kakao_account_id'))
  await self.db.execute(text('CREATE UNIQUE INDEX ix_users_kakao_account_id ON users(kakao_account_id)'))
  await self.db.commit()
  import ast
  from pathlib import Path
  await self.fixture(deleted=True)
  source=Path(__file__).parent/'fixtures'/'stage73_kakao_helper_20261025.py'
  namespace=dict(vars(users));exec(compile(ast.parse(source.read_text()),str(source),'exec'),namespace)
  with self.assertRaises(IntegrityError) as caught:
   await namespace['_find_or_create_kakao_user'](self.db,self.identity)
  self.assertEqual(getattr(caught.exception.orig,'sqlstate',None),'23505')
  self.assertEqual(users._integrity_constraint_name(caught.exception),'ix_users_kakao_account_id')
  await self.db.rollback();self.assertEqual(await self.count(),1)

 async def test_kakao_rejoin_is_not_subject_to_apple_cooldown(self):
  old=await self.fixture(deleted=True);old_id=old.id
  new,is_new=await users._find_or_create_kakao_user(self.db,self.identity)
  self.assertTrue(is_new);self.assertNotEqual(new.id,old_id);self.assertIsNotNone(old.deleted_at)

 async def google_fixture(self, *, deleted=False):
  user=await self.fixture(kakao=False)
  user.google_account_id='synthetic-google-id'
  if deleted:user.deleted_at=datetime.utcnow()-timedelta(days=60)
  await self.db.commit()
  return user,OAuthIdentity(user.google_account_id,user.email)

 async def test_google_deleted_identity_creates_new_user_preserving_old_id(self):
  old,identity=await self.google_fixture(deleted=True);old_id=old.id
  new,is_new=await users._find_or_create_oauth_user(self.db,identity,provider='google',account_id_field='google_account_id')
  self.assertTrue(is_new);self.assertNotEqual(new.id,old_id);self.assertEqual(old.google_account_id,identity.account_id);self.assertIsNotNone(old.deleted_at);self.assertEqual(new.status,UserStatus.USER_INFO_PENDING)

 async def test_google_deleted_identity_not_relinked_to_active_email(self):
  _,identity=await self.google_fixture(deleted=True)
  active=await self.fixture(kakao=False)
  with self.assertRaises(OAuthProviderError):
   await users._find_or_create_oauth_user(self.db,identity,provider='google',account_id_field='google_account_id')
  self.assertIsNone(active.google_account_id);self.assertEqual(await self.count(),2)

 async def test_google_new_identity_creates_pending_onboarding(self):
  user,is_new=await users._find_or_create_oauth_user(self.db,OAuthIdentity('synthetic-google-id','fixture@example.invalid'),provider='google',account_id_field='google_account_id')
  self.assertTrue(is_new);self.assertEqual(user.status,UserStatus.USER_INFO_PENDING)

 async def test_google_active_email_link_is_not_fresh_signup(self):
  prior=await self.fixture(kakao=False,status=UserStatus.ACTIVE)
  user,is_new=await users._find_or_create_oauth_user(self.db,OAuthIdentity('synthetic-google-id','fixture@example.invalid'),provider='google',account_id_field='google_account_id')
  self.assertEqual(user.id,prior.id);self.assertFalse(is_new);self.assertEqual(user.status,UserStatus.ACTIVE)

 async def test_google_rejoin_http_issues_new_subject_without_old_did(self):
  old,identity=await self.google_fixture(deleted=True);old_id=old.id
  with patch.object(users,'get_google_identity_from_access_token',AsyncMock(return_value=identity)),patch.object(users,'generate_jwt_token',side_effect=lambda uid,*args:'synthetic-'+str(uid)):
   from app.schemas.users import GoogleLoginRequest
   result=await users.login_with_google(GoogleLoginRequest(access_token='synthetic-provider-token'),'ko',None,self.db)
  self.assertTrue(result.success);self.assertTrue(result.is_new_user);self.assertTrue(result.profile_completion_required);self.assertNotEqual(result.token['access'],'synthetic-'+str(old_id));self.assertEqual(await self.count(),2)

class KakaoConstraintDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
 async def test_unknown_integrity_failure_rollback_and_private_details_not_logged(self):
  secret='synthetic-private-email-and-provider-token'
  driver=RuntimeError(secret);driver.constraint_name='ix_users_kakao_account_id'
  exc=IntegrityError('synthetic SQL '+secret,{'private':secret},driver);db=AsyncMock()
  with patch.object(users,'get_kakao_identity_from_access_token',AsyncMock(return_value=KakaoOAuthIdentity('synthetic','fixture@example.invalid'))),patch.object(users,'_find_or_create_kakao_user',AsyncMock(side_effect=exc)),self.assertLogs(users.logger,level='ERROR') as capture:
   result=await users.login_with_kakao(KakaoLoginRequest(access_token='synthetic-provider-token'),'ko',None,db)
  self.assertFalse(result.success);self.assertEqual(result.error,'KAKAO_LOGIN_FAILED');db.rollback.assert_awaited_once();out='\n'.join(capture.output);self.assertNotIn(secret,out);self.assertIn('constraint=ix_users_kakao_account_id',out)
 async def test_structured_nested_driver_and_unknown_fallback(self):
  cause=RuntimeError();cause.diag=SimpleNamespace(constraint_name='ix_users_kakao_account_id');outer=RuntimeError();outer.__cause__=cause
  self.assertEqual(users._integrity_constraint_name(IntegrityError(None,None,outer)),'ix_users_kakao_account_id')
  cause.diag.constraint_name='private@example.invalid';self.assertEqual(users._integrity_constraint_name(IntegrityError(None,None,outer)),'unknown')
  outer.__cause__=outer;self.assertEqual(users._integrity_constraint_name(IntegrityError(None,None,outer)),'unknown')
