"""Synthetic only; disposable localhost PostgreSQL, never a service database."""
import asyncio
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch, AsyncMock
from uuid import uuid4

import app.main
from fastapi import HTTPException
from sqlalchemy import select, text, update, func
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from app.models import Base
from app.models.users import User
from app.models.spaces import Space
from app.models.events import Event
from app.models.event_participants import EventParticipant
from app.models.space_calendar_entries import SpaceCalendarEntry
from app.services.space_provider_availability_service import provider_available, space_readable, assert_new_reservation_allowed
from app.services.space_calendar_service import create_event_occupancy
from app.routes import spaces as routes

URL=os.getenv('WITHDRAWN_SPACE_TEST_DATABASE_URL')

@unittest.skipUnless(URL, 'Requires disposable withdrawn_space_test PostgreSQL')
class WithdrawnSpaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        u=make_url(URL)
        if u.host not in {'127.0.0.1','localhost'} or u.database!='withdrawn_space_test':
            raise RuntimeError('Only disposable localhost withdrawn_space_test is allowed')
        self.engine=create_async_engine(URL,hide_parameters=True)
        async with self.engine.begin() as conn:
            await conn.execute(text('CREATE EXTENSION IF NOT EXISTS pg_trgm'))
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(self.engine,expire_on_commit=False) as db:
            self.owner=User(nickname='synthetic owner',status='ACTIVE')
            self.viewer=User(nickname='synthetic viewer',status='ACTIVE')
            self.outsider=User(nickname='synthetic outsider',status='ACTIVE')
            db.add_all([self.owner,self.viewer,self.outsider]);await db.flush()
            self.space=Space(space_id=uuid4().hex,name='synthetic',space_type='indoor',address='synthetic',
                owner_id=f'u_{self.owner.id}',status='completed',owner_type='공공',amenities={},accessibility={},sensors={},rating=0)
            db.add(self.space);await db.flush()
            self.event=Event(space_id=self.space.id,proposer_id=self.viewer.id,title='synthetic',activity_date='2027-01-05',
                start_time='10:00',end_time='11:00',activity_start_at=datetime(2027,1,5,1),activity_end_at=datetime(2027,1,5,2),
                expected_participants=5,status='risk_completed',lifecycle_status='PAYMENT_COMPLETED')
            db.add(self.event);await db.commit()
    async def asyncTearDown(self):await self.engine.dispose()
    async def withdraw(self):
        async with AsyncSession(self.engine) as db:
            await db.execute(update(User).where(User.id==self.owner.id).values(deleted_at=datetime.utcnow()));await db.commit()
    async def wait_for_lock(self,pid):
        async with self.engine.connect() as db:
            async with asyncio.timeout(5):
                while not await db.scalar(text("SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=:id"),{'id':pid}):
                    await asyncio.sleep(.02)

    async def test_public_filters_and_totals_immediately_exclude_withdrawn_owner(self):
        await self.withdraw()
        async with AsyncSession(self.engine) as db:
            self.assertIsNone(await db.scalar(select(Space.id).where(Space.id==self.space.id,provider_available())))
            self.assertEqual(await db.scalar(select(func.count()).select_from(Space).where(Space.id==self.space.id,provider_available())),0)
            self.assertIsNone(await db.scalar(select(Event.id).where(Event.id==self.event.id,Event.space.has(provider_available()))))
            self.assertIsNone((await db.get(Space,self.space.id)).deleted_at)
            self.assertIsNotNone(await db.get(Event,self.event.id))

    async def test_shared_links_profile_reviews_rules_and_availability_hide_from_public(self):
        await self.withdraw()
        async with AsyncSession(self.engine) as db:
            for viewer in [None,{'user_id':self.outsider.id}]:
                with self.assertRaises(HTTPException) as caught:
                    await routes.get_space(self.space.id,locale='ko',accept_language=None,db=db,user_data=viewer)
                self.assertEqual(caught.exception.status_code,404)
            with self.assertRaises(HTTPException) as caught:
                await routes.get_space_availability(self.space.id,datetime(2027,1,5,10),datetime(2027,1,5,11),db)
            self.assertEqual(caught.exception.status_code,404)

    async def test_existing_proposer_and_participant_retain_history_access_only(self):
        await self.withdraw()
        async with AsyncSession(self.engine) as db:
            db.add(EventParticipant(event_id=self.event.id,user_id=self.outsider.id,participant_count=1,application_status='CANCELLED'))
            await db.commit()
            for viewer in [self.viewer.id,self.outsider.id]:
                self.assertEqual(await db.scalar(select(Space.id).where(Space.id==self.space.id,space_readable(viewer))),self.space.id)
            with self.assertRaises(HTTPException):await assert_new_reservation_allowed(db,self.space.id)
            await db.rollback()

    async def test_active_institution_and_non_user_organization_owner_preserved(self):
        async with AsyncSession(self.engine) as db:
            await assert_new_reservation_allowed(db,self.space.id)
            self.assertEqual(await db.scalar(select(Space.id).where(Space.id==self.space.id,provider_available())),self.space.id)
            await db.execute(update(Space).where(Space.id==self.space.id).values(owner_id='organization_synthetic'))
            await db.commit()
        await self.withdraw()
        async with AsyncSession(self.engine) as db:
            await assert_new_reservation_allowed(db,self.space.id)
            self.assertEqual(await db.scalar(select(Space.id).where(Space.id==self.space.id,provider_available())),self.space.id)

    async def test_manual_space_deletion_never_reactivated(self):
        async with AsyncSession(self.engine) as db:
            await db.execute(update(Space).where(Space.id==self.space.id).values(deleted_at=datetime.utcnow()));await db.commit()
            with self.assertRaises(HTTPException) as caught:await assert_new_reservation_allowed(db,self.space.id)
            self.assertEqual(caught.exception.status_code,404)

    async def test_no_new_occupancy_after_withdrawal_or_partial_commit(self):
        await self.withdraw()
        async with AsyncSession(self.engine) as db:
            event=await db.get(Event,self.event.id)
            with self.assertRaises(HTTPException) as caught:await create_event_occupancy(db,event=event,user_id=self.viewer.id)
            self.assertEqual(caught.exception.detail['code'],'SPACE_PROVIDER_UNAVAILABLE')
            await db.rollback()
            self.assertEqual(await db.scalar(select(func.count()).select_from(SpaceCalendarEntry).where(SpaceCalendarEntry.event_id==self.event.id)),0)

    async def test_existing_occupancy_remains_idempotent_after_withdrawal(self):
        async with AsyncSession(self.engine) as db:
            event=await db.get(Event,self.event.id)
            await create_event_occupancy(db,event=event,user_id=self.viewer.id);await db.commit()
        await self.withdraw()
        async with AsyncSession(self.engine) as db:
            event=await db.get(Event,self.event.id)
            await create_event_occupancy(db,event=event,user_id=self.viewer.id);await db.commit()
            self.assertEqual(await db.scalar(select(func.count()).select_from(SpaceCalendarEntry).where(SpaceCalendarEntry.event_id==self.event.id)),1)

    async def test_withdrawal_commits_first_waiting_booking_is_rejected(self):
        async with AsyncSession(self.engine) as withdrawing, AsyncSession(self.engine) as booking:
            await withdrawing.execute(update(User).where(User.id==self.owner.id).values(deleted_at=datetime.utcnow()))
            pid=await booking.scalar(text('SELECT pg_backend_pid()'))
            task=asyncio.create_task(assert_new_reservation_allowed(booking,self.space.id))
            try:
                await self.wait_for_lock(pid);await withdrawing.commit()
                with self.assertRaises(HTTPException) as caught:await asyncio.wait_for(task,5)
                self.assertEqual(caught.exception.detail['code'],'SPACE_PROVIDER_UNAVAILABLE')
            finally:
                await withdrawing.rollback();await booking.rollback()
                if not task.done():task.cancel();await asyncio.gather(task,return_exceptions=True)

    async def test_booking_first_blocks_withdrawal_until_atomic_commit(self):
        async with AsyncSession(self.engine) as booking, AsyncSession(self.engine) as withdrawing:
            await assert_new_reservation_allowed(booking,self.space.id)
            pid=await withdrawing.scalar(text('SELECT pg_backend_pid()'))
            async def delete_owner():
                await withdrawing.execute(update(User).where(User.id==self.owner.id).values(deleted_at=datetime.utcnow()))
                await withdrawing.commit()
            task=asyncio.create_task(delete_owner())
            try:
                await self.wait_for_lock(pid)
                await create_event_occupancy(booking,event=await booking.get(Event,self.event.id),user_id=self.viewer.id)
                await booking.commit();await asyncio.wait_for(task,5)
                self.assertEqual(await booking.scalar(select(func.count()).select_from(SpaceCalendarEntry).where(SpaceCalendarEntry.event_id==self.event.id)),1)
            finally:
                await booking.rollback();await withdrawing.rollback()
                if not task.done():task.cancel();await asyncio.gather(task,return_exceptions=True)

    async def test_direct_proposal_cannot_bypass_discovery_filter(self):
        from app.routes import events
        from app.schemas.events import EventProposalRequest
        await self.withdraw()
        request=EventProposalRequest(space_id=self.space.id,title='synthetic',activity_date='2027-01-05',
            start_time='10:00',end_time='11:00',expected_participants=2)
        async with AsyncSession(self.engine) as db:
            async def database():yield db
            with patch.object(events,'get_async_db',database), patch.object(events,'assert_transaction_allowed',new_callable=AsyncMock) as policy:
                with self.assertRaises(HTTPException) as caught:
                    await events.propose_event(request,locale='ko',accept_language=None,user_data={'user_id':self.viewer.id},db=db)
                self.assertEqual(caught.exception.detail['code'],'SPACE_PROVIDER_UNAVAILABLE')
                policy.assert_not_awaited()
            await db.rollback()

    async def test_local_and_external_search_cannot_reexpose_withdrawn_provider(self):
        unique='synthetic-withdrawn-'+uuid4().hex
        async with AsyncSession(self.engine) as db:
            await db.execute(update(Space).where(Space.id==self.space.id).values(name=unique));await db.commit()
        await self.withdraw()
        async with AsyncSession(self.engine) as db:
            local=await routes._search_local_spaces_response(db,q=unique,limit=5,offset=0)
            self.assertEqual((local.total_count,local.items),(0,[]))
            with patch.object(routes.api_and_d_client,'search',new_callable=AsyncMock,
                return_value=(200,{'results':[{'space_id':self.space.space_id}]})) as external:
                response=await routes.search_spaces(q=unique,limit=5,offset=0,latitude=None,longitude=None,
                    distance_km=None,sw_lat=None,sw_lng=None,ne_lat=None,ne_lng=None,space_type=None,
                    purpose=[],has_parking=False,pet_friendly=False,has_power_outlet=False,
                    sort='registered_desc',local_search=False,db=db,user_data=None)
                self.assertEqual((response.total_count,response.items),(0,[]))
                external.assert_awaited_once()

    async def test_two_booking_checks_do_not_create_space_lock_upgrade_deadlock(self):
        barrier=asyncio.Barrier(2)
        async def book():
            async with AsyncSession(self.engine) as db:
                await assert_new_reservation_allowed(db,self.space.id)
                await barrier.wait()
                await create_event_occupancy(db,event=await db.get(Event,self.event.id),user_id=self.viewer.id)
                await db.commit()
        async with asyncio.timeout(10):await asyncio.gather(book(),book())
        async with AsyncSession(self.engine) as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(SpaceCalendarEntry).where(SpaceCalendarEntry.event_id==self.event.id)),1)


# Reuse the existing real QR fixture and its regressions, including policy/DID mocks.
import tests.test_qr_onsite_participation as qr_fixture

class WithdrawnProviderQrTests(qr_fixture.QrOnsiteParticipationTests):
    async def test_new_onsite_join_blocked_before_external_did_call(self):
        self.owner.deleted_at=datetime.utcnow();await self.db.commit()
        with self.assertRaises(HTTPException) as caught:await self.checkin()
        self.assertEqual(caught.exception.detail['code'],'SPACE_PROVIDER_UNAVAILABLE')
        self.did.assert_not_awaited();self.push.assert_not_awaited()
        self.assertEqual(await self.rows_count(EventParticipant),0)

    async def test_existing_attendee_checkin_remains_available_after_provider_withdrawal(self):
        first=await self.checkin()
        self.owner.deleted_at=datetime.utcnow();await self.db.commit()
        second=await self.checkin()
        self.assertEqual(first.event_participant_id,second.event_participant_id)
        self.assertFalse(second.participant_created)
        self.assertEqual(await self.rows_count(EventParticipant),1)
