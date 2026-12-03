"""Payment concurrency checks for a disposable local PostgreSQL database."""
import asyncio
import os
import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import app.main  # noqa: F401  (initialize ORM relationships)
from fastapi import BackgroundTasks
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import Base
from app.models.event_participants import EventParticipant
from app.models.event_payments import EventPayment
from app.models.events import Event
from app.models.spaces import Space
from app.models.users import User
from app.routes import payments
from app.schemas.event_payments import EventPaymentPatchRequest

URL = os.getenv("PAYMENT_CONCURRENCY_TEST_DATABASE_URL")


@unittest.skipUnless(URL, "Requires disposable PostgreSQL")
class PaymentGetConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = make_url(URL)
        if url.host not in {"localhost", "127.0.0.1"} or url.database != "payment_concurrency_test":
            raise RuntimeError("Only the disposable local payment_concurrency_test database is allowed")
        self.engine = create_async_engine(url, hide_parameters=True)
        self.addAsyncCleanup(self.engine.dispose)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as db:
            await db.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await db.run_sync(Base.metadata.create_all)
            migration = Path(__file__).parents[1] / "alembic/versions/20261014180000_policy_moderation.py"
            spec = spec_from_file_location("moderation_migration", migration)
            module = module_from_spec(spec)
            spec.loader.exec_module(module)
            for ddl in module.DDL:
                if ddl.startswith(("CREATE TABLE moderation_cases ", "CREATE TABLE user_blocks ", "CREATE TABLE user_sanctions ")):
                    await db.execute(text(ddl.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1)))
                elif ddl.startswith(("CREATE FUNCTION policy_assert_new_transaction(", "CREATE FUNCTION policy_guard_transaction_write(")):
                    await db.execute(text(ddl.replace("CREATE FUNCTION ", "CREATE OR REPLACE FUNCTION ", 1)))
                elif ddl.startswith("CREATE TRIGGER policy_guard_payments "):
                    await db.execute(text("DROP TRIGGER IF EXISTS policy_guard_payments ON event_payments"))
                    await db.execute(text(ddl))

        async with self.sessions.begin() as db:
            owner, host, guest = [User(nickname=name, status="ACTIVE") for name in ("owner", "host", "guest")]
            db.add_all([owner, host, guest])
            await db.flush()
            space = Space(space_id=uuid4().hex, owner_id=f"u_{owner.id}", name="fixture",
                          space_type="실내", address="fixture", status="completed", fee_amount=10000,
                          amenities={}, accessibility={}, sensors={}, rating=0)
            db.add(space)
            await db.flush()
            event = Event(space_id=space.id, proposer_id=host.id, title="fixture",
                          activity_date="2099-01-01", start_time="09:00", end_time="10:00",
                          expected_participants=5, status="risk_completed", lifecycle_status="PAYMENT_PENDING",
                          risk_assess_result={"risk_score": 42})
            db.add(event)
            await db.flush()
            participant = EventParticipant(event_id=event.id, user_id=guest.id, application_status="APPROVED")
            db.add(participant)
            await db.flush()
            draft = EventPayment(event_id=event.id, user_id=host.id, payment_reference=uuid4().hex,
                                 final_amount=111)
            participant_draft = EventPayment(event_id=event.id, user_id=guest.id, event_participant_id=participant.id,
                                             payment_reference=uuid4().hex, final_amount=222)
            db.add_all([draft, participant_draft])
            await db.flush()
            self.event_id, self.host_id, self.payment_id = event.id, host.id, draft.id
            self.participant_id, self.guest_id = participant.id, guest.id

    async def get_payment(self, db):
        return await payments.get_payment_for_event(self.event_id, locale="ko", accept_language=None,
                                                    user_data={"user_id": self.host_id}, db=db)

    async def patch_payment(self, db):
        return await payments.patch_payment(
            self.payment_id,
            EventPaymentPatchRequest(current_step="breakdown_review", self_assessment_credit_opt_in=True),
            BackgroundTasks(), locale="ko", accept_language=None, user_data={"user_id": self.host_id}, db=db,
        )

    async def test_get_can_finish_while_patch_holds_policy_lock(self):
        locked = asyncio.Event()
        release = asyncio.Event()
        load = payments.get_payment_context_by_payment_id

        async def pause_patch_after_lock(*args, **kwargs):
            locked.set()
            await release.wait()
            return await load(*args, **kwargs)

        async with self.sessions() as reader, self.sessions() as writer, self.sessions() as monitor:
            for db in (reader, writer):
                await db.execute(text("SET LOCAL deadlock_timeout = '500ms'"))
            reader_pid = await reader.scalar(text("SELECT pg_backend_pid()"))
            with patch.object(payments, "get_payment_context_by_payment_id", pause_patch_after_lock):
                patch_task = asyncio.create_task(self.patch_payment(writer))
                try:
                    await asyncio.wait_for(locked.wait(), 3)
                    get_task = asyncio.create_task(self.get_payment(reader))

                    async def completed_or_waiting():
                        while not get_task.done():
                            if await monitor.scalar(text("""
                                SELECT EXISTS(SELECT 1 FROM pg_locks
                                    WHERE pid=:pid AND locktype='advisory' AND NOT granted)
                            """), {"pid": reader_pid}):
                                return True
                            await asyncio.sleep(.01)
                        return False

                    reader_waited_for_policy_lock = await asyncio.wait_for(completed_or_waiting(), 3)
                finally:
                    release.set()
                patch_result, get_result = await asyncio.wait_for(
                    asyncio.gather(patch_task, get_task, return_exceptions=True), 5,
                )
            for result in (patch_result, get_result):
                if isinstance(result, Exception):
                    self.fail(f"concurrent payment requests raised {type(result).__name__}: "
                              f"SQLSTATE {getattr(getattr(result, 'orig', None), 'sqlstate', None)}")
            self.assertFalse(reader_waited_for_policy_lock)
            self.assertTrue(patch_result.self_assessment_credit_opt_in)

    async def test_get_loaded_before_patch_cannot_overwrite_saved_quote(self):
        read = asyncio.Event()
        release = asyncio.Event()
        load = payments.get_payment_by_event

        async def hold_stale_payment(*args, **kwargs):
            payment = await load(*args, **kwargs)
            read.set()
            await release.wait()
            return payment

        async with self.sessions() as reader, self.sessions() as writer:
            with patch.object(payments, "get_payment_by_event", hold_stale_payment):
                get_task = asyncio.create_task(self.get_payment(reader))
                try:
                    await asyncio.wait_for(read.wait(), 3)
                    patch_result = await self.patch_payment(writer)
                finally:
                    release.set()
                await asyncio.wait_for(get_task, 5)

        async with self.sessions() as db:
            stored = await db.get(EventPayment, self.payment_id)
            self.assertEqual(stored.current_step, "breakdown_review")
            self.assertTrue(stored.self_assessment_credit_opt_in)
            self.assertEqual(stored.fee_breakdown["risk_reduction"]["risk_reduction_score"], -4)
            self.assertEqual(float(stored.final_amount), patch_result.quote.final_amount)
            self.assertEqual(stored.updated_at, patch_result.updated_at)
            response = await self.get_payment(db)
            self.assertEqual(response.quote.final_amount, patch_result.quote.final_amount)
            self.assertEqual(response.quote.breakdown.risk_reduction["risk_reduction_score"], -4)

    async def test_all_payment_gets_work_in_read_only_transactions(self):
        async with self.sessions() as db:
            await db.execute(text("SET TRANSACTION READ ONLY"))
            event_get = await self.get_payment(db)
            id_get = await payments.get_payment(self.payment_id, locale="ko", accept_language=None,
                                                user_data={"user_id": self.host_id}, db=db)
            participant_get = await payments.get_payment_for_event_participation(
                self.participant_id, locale="ko", accept_language=None, user_data={"user_id": self.guest_id}, db=db,
            )
            self.assertEqual(event_get.quote, id_get.quote)
            self.assertNotEqual(event_get.quote.final_amount, 111)
            self.assertNotEqual(participant_get.quote.final_amount, 222)
            self.assertEqual(await db.scalar(select(EventPayment.final_amount).where(EventPayment.id == self.payment_id)), 111)
