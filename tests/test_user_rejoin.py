"""Local PostgreSQL only; no provider, live DB, or existing-account operations."""
import asyncio
import importlib.util
import os
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch,AsyncMock
from types import SimpleNamespace
import httpx
import jwt
from sqlalchemy import text,select
from sqlalchemy.exc import IntegrityError
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI,APIRouter,Depends,BackgroundTasks
import test_kakao_deactivated as prior_tests
from test_kakao_deactivated import URL
from app.routes import users
from app.models.users import User
from app.schemas.users import UserStatus,SendVerificationEmailRequest
from app.services.kakao_oauth_service import KakaoOAuthIdentity,KakaoOAuthError
from app.services.social_oauth import OAuthIdentity,OAuthProviderError
from app.config.db import get_async_db
from app.services.policy_access_service import enforce_activity_access
from app.services.user_identity_service import assert_active_subject

@unittest.skipUnless(URL,'Dedicated local fixture required')
class RejoinPolicyTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  await prior_tests.KakaoDeactivatedTests.asyncSetUp(self)
  self.identity=KakaoOAuthIdentity("synthetic-kakao-id","fixture@example.com")
 asyncTearDown=prior_tests.KakaoDeactivatedTests.asyncTearDown
 async def fixture(self,**kwargs):
  kwargs.setdefault("email","fixture@example.com")
  return await prior_tests.KakaoDeactivatedTests.fixture(self,**kwargs)
 count=prior_tests.KakaoDeactivatedTests.count

 async def test_concurrent_kakao_rejoin_produces_exactly_one_new_subject(self):
  old=await self.fixture(deleted=True);old_id=old.id
  async def login():
   async with self.sessions() as db:
    u,new=await users._find_or_create_kakao_user(db,self.identity);await db.commit();return u.id,new
  results=await asyncio.wait_for(asyncio.gather(login(),login(),login()),8)
  self.assertEqual(len({x[0] for x in results}),1);self.assertNotEqual(results[0][0],old_id);self.assertEqual(sum(x[1] for x in results),1);self.assertEqual(await self.count(),2)

 async def test_concurrent_google_rejoin_and_deleted_identity_history_preserved(self):
  old=await self.fixture(deleted=True,kakao=False);old.google_account_id='fixture-google';await self.db.commit();old_id=old.id
  async def login():
   async with self.sessions() as db:
    u,new=await users._find_or_create_oauth_user(db,OAuthIdentity('fixture-google','fixture@example.com'),provider='google',account_id_field='google_account_id');await db.commit();return u.id,new
  results=await asyncio.wait_for(asyncio.gather(login(),login()),8)
  self.assertEqual(results[0][0],results[1][0]);self.assertNotEqual(results[0][0],old_id);self.assertEqual(sum(x[1] for x in results),1)
  await self.db.refresh(old);self.assertEqual(old.google_account_id,'fixture-google');self.assertIsNotNone(old.deleted_at)

 async def test_two_active_provider_ids_for_same_email_are_not_created(self):
  async def login(account):
   async with self.sessions() as db:
    try:
     u,new=await users._find_or_create_kakao_user(db,KakaoOAuthIdentity(account,'FIXTURE@example.com'));await db.commit();return u.id
    except KakaoOAuthError as e:await db.rollback();return e.code
  results=await asyncio.wait_for(asyncio.gather(login('fixture-one'),login('fixture-two')),8)
  self.assertEqual(sum(isinstance(x,int) for x in results),1);self.assertIn('KAKAO_ACCOUNT_CONFLICT',results);self.assertEqual(await self.count(),1)

 async def test_active_casefold_email_unique_and_tombstones_are_reusable(self):
  old=await self.fixture(deleted=True)
  self.db.add(User(email='  FIXTURE@EXAMPLE.COM  ',status=UserStatus.EMAIL_PENDING));await self.db.commit()
  self.db.add(User(email='fixture@example.com',status=UserStatus.EMAIL_PENDING))
  with self.assertRaises(IntegrityError):await self.db.flush()
  await self.db.rollback();self.assertEqual(await self.count(),2)

 async def test_email_signup_rejoin_does_not_revive_or_copy_profile(self):
  old=await self.fixture(deleted=True);old_id=old.id;old.nickname='old fixture profile';old.did_id='synthetic-revoked-did';await self.db.commit()
  with patch.object(users.EmailUtil,'send_templated_email',return_value=True):
   response=await users.signup(SendVerificationEmailRequest(request_type='SIGNUP_USER',email='FIXTURE@example.com'),'ko',None,self.db)
  self.assertTrue(response.success)
  new=(await self.db.execute(select(User).where(User.deleted_at.is_(None)))).scalar_one();self.assertNotEqual(new.id,old_id);self.assertEqual(new.status,UserStatus.EMAIL_PENDING);self.assertIsNone(new.nickname);self.assertIsNone(new.did_id)

 async def test_concurrent_email_signup_resends_one_pending_identity(self):
  async def signup():
   async with self.sessions() as db:
    return await users.signup(SendVerificationEmailRequest(request_type='SIGNUP_USER',email='fixture@example.com'),'ko',None,db)
  with patch.object(users.EmailUtil,'send_templated_email',return_value=True):
   r=await asyncio.wait_for(asyncio.gather(signup(),signup()),8)
  self.assertTrue(all(x.success for x in r));self.assertEqual(await self.count(),1)

 async def test_blocked_email_signup_cannot_reset_account_status(self):
  old=await self.fixture(kakao=False,status=UserStatus.BLOCKED)
  with patch.object(users.EmailUtil,'send_templated_email') as send:
   result=await users.signup(SendVerificationEmailRequest(request_type='SIGNUP_USER',email='fixture@example.com'),'ko',None,self.db)
  self.assertFalse(result.success);send.assert_not_called();await self.db.refresh(old);self.assertEqual(old.status,UserStatus.BLOCKED)

 async def test_old_subject_cannot_authorize_new_account_or_inherit_space(self):
  old=await self.fixture(deleted=True);old_id=old.id
  await self.db.execute(text('CREATE TABLE fixture_spaces(id integer PRIMARY KEY,owner_id text,status text)'));await self.db.execute(text("INSERT INTO fixture_spaces VALUES(1,:owner,'completed')"),{'owner':f'u_{old_id}'});await self.db.commit()
  new,_=await users._find_or_create_kakao_user(self.db,self.identity);await self.db.commit();new_id=new.id
  app=FastAPI();router=APIRouter(dependencies=[Depends(enforce_activity_access)])
  @router.get('/owned')
  async def owned(user=Depends(users.get_user_from_token),db=Depends(get_async_db)):
   return {'ids':list((await db.execute(text('SELECT id FROM fixture_spaces WHERE owner_id=:owner'),{'owner':f"u_{user['user_id']}"})).scalars())}
  app.include_router(router)
  async def db():yield self.db
  app.dependency_overrides[get_async_db]=db
  def token(uid):return jwt.encode({'iss':'PTC','aud':'PTC','user_id':uid,'email':'fixture@example.com','exp':datetime.now(timezone.utc)+timedelta(minutes=5)},'synthetic-rejoin-signing-key',algorithm='HS256')
  with patch.object(users,'JWT_SECRET_KEY','synthetic-rejoin-signing-key'),patch('app.services.moderation_visibility_service.prepare_read_policy',AsyncMock()):
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://fixture') as client:
    r=await client.get('/owned',headers={'Authorization':'Bearer '+token(old_id)});self.assertEqual(r.status_code,401)
    r=await client.get('/owned',headers={'Authorization':'Bearer '+token(new_id)});self.assertEqual(r.status_code,200);self.assertEqual(r.json()['ids'],[])
  self.assertEqual((await self.db.execute(text('SELECT owner_id FROM fixture_spaces'))).scalar_one(),f'u_{old_id}')

 async def test_deactivation_leaves_space_booking_and_participation_unchanged(self):
  old=await self.fixture(status=UserStatus.ACTIVE);old_id=old.id
  await self.db.execute(text('CREATE TABLE fixture_history(kind text,user_id bigint,state text)'))
  for kind in ['space','future_booking','participation','role']:
   await self.db.execute(text("INSERT INTO fixture_history VALUES(:kind,:uid,'unchanged')"),{'kind':kind,'uid':old_id})
  await self.db.commit()
  async def db():yield self.db
  tasks=BackgroundTasks()
  with patch.object(users,'get_async_db',db):await users.deactivate_account(tasks,{'user_id':old_id},self.db)
  self.assertEqual(len(tasks.tasks),1)
  values=(await self.db.execute(text('SELECT user_id,state FROM fixture_history'))).all();self.assertEqual(values,[(old_id,'unchanged')]*4)
  await self.db.refresh(old);self.assertIsNotNone(old.deleted_at)

 async def test_apple_immediate_rejoin_creates_new_id_without_clearing_old_id(self):
  old=await self.fixture(deleted=True,kakao=False);old.apple_account_id='fixture-apple';old.deleted_at=datetime.utcnow();await self.db.commit();old_id=old.id
  new,is_new=await users._find_or_create_oauth_user(self.db,OAuthIdentity('fixture-apple',old.email),provider='apple',account_id_field='apple_account_id')
  self.assertTrue(is_new);self.assertNotEqual(new.id,old_id);self.assertEqual(old.apple_account_id,'fixture-apple');self.assertIsNotNone(old.deleted_at);self.assertEqual(new.status,UserStatus.USER_INFO_PENDING)

 async def test_migration_upgrade_and_safe_downgrade_refusal(self):
  path=Path(__file__).parents[1]/'alembic/versions/20261025100000_active_user_identities.py';spec=importlib.util.spec_from_file_location('fixture_migration',path);migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
  async with self.engine.begin() as conn:
   for provider in migration.PROVIDERS:
    await conn.execute(text('DROP INDEX ix_users_'+provider+'_account_id'));await conn.execute(text('CREATE UNIQUE INDEX ix_users_'+provider+'_account_id ON users('+provider+'_account_id)'))
   await conn.execute(text('DROP INDEX ux_users_active_email'))
   def apply(c):
    with patch.object(migration,'op',Operations(MigrationContext.configure(c))):migration.upgrade()
   await conn.run_sync(apply)
  old=await self.fixture(deleted=True);new,_=await users._find_or_create_kakao_user(self.db,self.identity);await self.db.commit()
  with self.assertRaisesRegex(RuntimeError,'downgrade refused'):
   async with self.engine.begin() as conn:
    def down(c):
     with patch.object(migration,'op',Operations(MigrationContext.configure(c))):migration.downgrade()
    await conn.run_sync(down)
  self.assertEqual(await self.count(),2)

 async def test_migration_duplicate_preflight_does_not_delete_or_merge(self):
  path=Path(__file__).parents[1]/'alembic/versions/20261025100000_active_user_identities.py';spec=importlib.util.spec_from_file_location('fixture_bad_migration',path);migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
  async with self.engine.begin() as conn:
   await conn.execute(text('DROP INDEX ux_users_active_email'))
   await conn.execute(text("INSERT INTO users(email,status) VALUES('fixture@example.com','EMAIL_PENDING'),('FIXTURE@example.com','EMAIL_PENDING')"))
  with self.assertRaisesRegex(RuntimeError,'explicit remediation'):
   async with self.engine.begin() as conn:
    def apply(c):
     with patch.object(migration,'op',Operations(MigrationContext.configure(c))):migration.upgrade()
    await conn.run_sync(apply)
  self.assertEqual(await self.count(),2)

 async def test_migration_unknown_global_email_index_is_not_silently_removed(self):
  path=Path(__file__).parents[1]/'alembic/versions/20261025100000_active_user_identities.py';spec=importlib.util.spec_from_file_location('fixture_unexpected_migration',path);migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
  async with self.engine.begin() as conn:
   await conn.execute(text('CREATE UNIQUE INDEX fixture_global_email ON users(email)'))
  with self.assertRaisesRegex(RuntimeError,'schema review'):
   async with self.engine.begin() as conn:
    def apply(c):
     with patch.object(migration,'op',Operations(MigrationContext.configure(c))):migration.upgrade()
    await conn.run_sync(apply)
  self.assertEqual((await self.db.execute(text("SELECT count(*) FROM pg_indexes WHERE indexname='fixture_global_email'"))).scalar_one(),1)

 async def test_deleted_jwt_cannot_mutate_old_space_and_new_id_is_not_its_owner(self):
  from fastapi import HTTPException
  old=await self.fixture(deleted=True);old_id=old.id
  await self.db.execute(text('CREATE TABLE fixture_spaces(id integer PRIMARY KEY,owner_id text,state text)'))
  await self.db.execute(text("INSERT INTO fixture_spaces VALUES(1,:owner,'original')"),{'owner':f'u_{old_id}'});await self.db.commit()
  new,_=await users._find_or_create_kakao_user(self.db,self.identity);await self.db.commit();new_id=new.id
  app=FastAPI();router=APIRouter(dependencies=[Depends(enforce_activity_access)])
  @router.patch('/api/spaces/{space_id}')
  async def edit_fixture_space(space_id:int,user=Depends(users.get_user_from_token),db=Depends(get_async_db)):
   owner=(await db.execute(text('SELECT owner_id FROM fixture_spaces WHERE id=:id'),{'id':space_id})).scalar_one()
   if owner!=f"u_{user['user_id']}":raise HTTPException(403,detail='Not the owner')
   await db.execute(text("UPDATE fixture_spaces SET state='changed' WHERE id=:id"),{'id':space_id});return {'updated':True}
  app.include_router(router)
  async def db():yield self.db
  app.dependency_overrides[get_async_db]=db
  def token(uid):return jwt.encode({'iss':'PTC','aud':'PTC','user_id':uid,'exp':datetime.now(timezone.utc)+timedelta(minutes=5)},'synthetic-mutation-key',algorithm='HS256')
  with patch.object(users,'JWT_SECRET_KEY','synthetic-mutation-key'),patch('app.services.policy_access_service.consent_status',AsyncMock(return_value={'signup_pending':False,'required_consent_missing':False})),patch('app.services.policy_access_service.active_sanctions',AsyncMock(return_value=[])),patch('app.services.policy_access_service.assert_no_sanction',AsyncMock()):
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://fixture') as client:
    r=await client.patch('/api/spaces/1',headers={'Authorization':'Bearer '+token(old_id)});self.assertEqual(r.status_code,401)
    r=await client.patch('/api/spaces/1',headers={'Authorization':'Bearer '+token(new_id)});self.assertEqual(r.status_code,403)
  self.assertEqual((await self.db.execute(text('SELECT state FROM fixture_spaces'))).scalar_one(),'original')

 async def test_apple_and_naver_concurrent_rejoin_each_create_one_new_subject(self):
  for provider in ['apple','naver']:
   with self.subTest(provider=provider):
    field=provider+'_account_id';email='fixture-'+provider+'@example.com';account='fixture-'+provider
    old=await self.fixture(deleted=True,kakao=False,email=email);setattr(old,field,account);await self.db.commit();old_id=old.id
    async def login():
     async with self.sessions() as db:
      user,new=await users._find_or_create_oauth_user(db,OAuthIdentity(account,email),provider=provider,account_id_field=field);await db.commit();return user.id,new
    result=await asyncio.wait_for(asyncio.gather(login(),login()),8)
    self.assertEqual(result[0][0],result[1][0]);self.assertNotEqual(result[0][0],old_id);self.assertEqual(sum(x[1] for x in result),1)
    await self.db.refresh(old);self.assertEqual(getattr(old,field),account);self.assertIsNotNone(old.deleted_at)

 async def test_apple_and_naver_rejoin_do_not_link_another_active_email_account(self):
  for provider in ['apple','naver']:
   with self.subTest(provider=provider):
    field=provider+'_account_id';email='conflict-'+provider+'@example.com';account='conflict-'+provider
    old=await self.fixture(deleted=True,kakao=False,email=email);setattr(old,field,account);await self.db.commit()
    active=await self.fixture(kakao=False,email=email)
    with self.assertRaises(OAuthProviderError) as err:await users._find_or_create_oauth_user(self.db,OAuthIdentity(account,email),provider=provider,account_id_field=field)
    self.assertEqual(err.exception.code,provider.upper()+'_EMAIL_ACCOUNT_CONFLICT');self.assertIsNone(getattr(active,field));self.assertEqual(getattr(old,field),account)

 async def test_apple_verified_token_checks_remain_enforced_without_external_requests(self):
  import json
  from cryptography.hazmat.primitives.asymmetric import rsa
  from app.services import apple_oauth_service as apple
  key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
  other=rsa.generate_private_key(public_exponent=65537,key_size=2048)
  jwk=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()));jwk['kid']='fixture-key'
  now=datetime.now(timezone.utc)
  base={'iss':'https://fixture.apple.example','aud':'fixture.app','sub':'fixture-apple','iat':now,'exp':now+timedelta(minutes=5),'nonce':'fixture-nonce','email':'fixture-apple@example.com','email_verified':True}
  def token(values,signer=key):return jwt.encode(values,signer,algorithm='RS256',headers={'kid':'fixture-key'})
  with patch.object(apple.config,'APPLE_OAUTH_CLIENT_IDS',['fixture.app']),patch.object(apple.config,'APPLE_OAUTH_ISSUER','https://fixture.apple.example'),patch.object(apple,'_get_apple_jwks',AsyncMock(return_value=[jwk])):
   identity=await apple.get_apple_identity_from_identity_token(token(base),'fixture-nonce');self.assertEqual(identity.account_id,'fixture-apple')
   cases=[({**base,'aud':'wrong.app'},key,'fixture-nonce'),({**base,'iss':'https://wrong.example'},key,'fixture-nonce'),({**base,'exp':now-timedelta(seconds=1)},key,'fixture-nonce'),(base,other,'fixture-nonce'),(base,key,'wrong-nonce'),({**base,'email_verified':False},key,'fixture-nonce')]
   for claims,signer,nonce in cases:
    with self.assertRaises(OAuthProviderError):await apple.get_apple_identity_from_identity_token(token(claims,signer),nonce)
