"""QR route integration tests; only disposable local qr_test* PostgreSQL."""
import asyncio
import importlib.util
import json
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.main  # noqa: F401 -- Register every ORM relationship.
from app.models import Base
from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_participants import EventParticipant
from app.models.event_payments import EventPayment
from app.models.event_runtime_qr_codes import EventRuntimeQrCode
from app.models.events import Event
from app.models.spaces import Space
from app.models.term_revisions import TermRevision
from app.models.terms import Term
from app.models.user_term_consents import UserTermConsent
from app.models.users import User
from app.routes import events as routes
from app.schemas.events import EventQrCheckInRequest
from app.schemas.users import UserStatus
from app.services.moderation_core import policy_lock
from app.services import did_business_service as business


URL = os.getenv("QR_CHECKIN_TEST_DATABASE_URL")


@unittest.skipUnless(URL, "Requires disposable local PostgreSQL")
class QrOnsiteParticipationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        url = make_url(URL)
        if url.host not in {"localhost", "127.0.0.1"} or not url.database.startswith("qr_test"):
            raise RuntimeError("Only disposable local qr_test databases are allowed")
        engine = create_engine(URL.replace("postgresql+asyncpg://", "postgresql://"))
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            Base.metadata.create_all(conn)
            spec = importlib.util.spec_from_file_location("qr_policy_fixture", "alembic/versions/20261014180000_policy_moderation.py")
            migration = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(migration)
            with Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
        engine.dispose()

    async def asyncSetUp(self):
        self.engine = create_async_engine(URL, hide_parameters=True)
        self.addAsyncCleanup(self.engine.dispose)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.db = self.sessions()
        self.addAsyncCleanup(self.db.close)
        await self.db.execute(text("TRUNCATE users,terms,spaces CASCADE"))
        self.users = [User(nickname=f"QR fixture {i}", status=UserStatus.ACTIVE) for i in range(4)]
        self.db.add_all(self.users)
        await self.db.flush()
        self.owner, self.host, self.visitor, self.other = self.users
        self.terms = []
        for key in ("settings_service_terms_v1", "settings_privacy_policy_v1"):
            term = Term(term_key=key, locale="ko", term_type="CONTRACT_STANDARD", category="TEST", title="fixture", content="fixture", is_active=True, is_required=True)
            self.db.add(term)
            await self.db.flush()
            revision = TermRevision(term_id=term.id, revision_number=1, title="fixture", content="fixture", metadata_json={"version": "1.0", "effective_at": "2026-01-01"}, document_hash="a" * 64, change_reason="fixture", changed_by="fixture", created_at=datetime.utcnow())
            self.db.add(revision)
            await self.db.flush()
            term.current_revision_id = revision.id
            await self.db.flush()
            for user in self.users:
                self.db.add(UserTermConsent(user_id=user.id, term_id=term.id, term_revision_id=revision.id, term_key=key, document_type="SERVICE_TERMS", document_version="1.0"))
            self.terms.append(term)
        self.space = Space(space_id="qr-fixture", name="fixture", space_type="실내", address="fixture", owner_id=f"u_{self.owner.id}", status="completed", amenities={}, accessibility={}, sensors={}, rating=0, fee_policy="유료", fee_amount=10000)
        self.db.add(self.space)
        await self.db.flush()
        now = datetime.utcnow()
        self.event = Event(space_id=self.space.id, proposer_id=self.host.id, activity_date=now.strftime("%Y-%m-%d"), activity_start_at=now-timedelta(minutes=5), activity_end_at=now+timedelta(hours=1), title="fixture", expected_participants=3, status="risk_completed", lifecycle_status="PAYMENT_COMPLETED", reservation_type="MEETING")
        self.db.add(self.event)
        await self.db.flush()
        self.qr = EventRuntimeQrCode(event_id=self.event.id, issued_by_user_id=self.host.id, qr_token="local-qr-fixture", expires_at=now+timedelta(hours=1), is_active=True)
        self.db.add(self.qr)
        await self.db.commit()
        self.did = self.enterContext(patch.object(routes, "verify_usage_proof_for_event_user", new_callable=AsyncMock, return_value={"success": True}))
        self.push = self.enterContext(patch.object(routes, "enqueue_push_notification", new_callable=AsyncMock))
        self.enterContext(patch.object(routes.config, "DID_ALLOW_USAGE_PROOF_BYPASS_ON_DEV", False))

    async def asyncTearDown(self):
        await self.db.rollback()
        await self.db.close()
        await self.engine.dispose()

    async def checkin(self, *, db=None, user=None, request=None, token=None):
        return await routes.qr_checkin_event(
            request=request or EventQrCheckInRequest(qr_token=self.qr.qr_token), qr_token=token,
            locale=None, accept_language=None, user_data={"user_id": (user or self.visitor).id}, db=db or self.db,
        )

    async def rows_count(self, model):
        return (await self.db.execute(select(func.count()).select_from(model))).scalar_one()

    async def assert_denied(self, code, *, user=None):
        with self.assertRaises(HTTPException) as caught:
            await self.checkin(user=user)
        self.assertEqual(caught.exception.detail["code"], code)
        self.assertEqual(await self.rows_count(EventAttendanceLog), 0)

    async def participant(self, user=None, **fields):
        row = EventParticipant(event_id=self.event.id, user_id=(user or self.visitor).id, **fields)
        self.db.add(row)
        await self.db.flush()
        return row

    async def sanction(self, user):
        case_id = (await self.db.execute(text("""INSERT INTO moderation_cases(kind,reporter_user_id,target_user_id,target_type,target_id,reason,snapshot,snapshot_hash)
            VALUES ('REPORT',:reporter,:target,'PROFILE',:target,'fixture','{}','fixture') RETURNING id"""),
            {"reporter": self.other.id, "target": user.id})).scalar_one()
        await self.db.execute(text("""INSERT INTO user_sanctions(user_id,case_id,sanction_type,public_reason,applied_by)
            VALUES (:id,:case,'SUSPENDED','fixture',1)"""), {"id": user.id, "case": case_id})

    async def test_paid_space_walkin_needs_no_prior_application_or_additional_consent(self):
        result = await self.checkin()
        self.assertTrue(result.participant_created)
        self.assertEqual(result.status, "CHECKED_IN")
        row = await self.db.get(EventParticipant, result.event_participant_id)
        self.assertEqual((row.participant_count, row.application_status), (1, "APPLIED"))
        self.assertFalse(row.agreed_event_policy)
        self.assertEqual(row.agreed_rule_term_ids, [])
        self.assertEqual(row.applicant_contact_snapshot, {"source": "ONSITE_QR"})
        self.assertEqual(await self.rows_count(EventPayment), 0)
        self.assertEqual(await self.rows_count(EventAttendanceLog), 1)
        self.assertEqual((await self.db.execute(text("SELECT count(*) FROM moderation_audits WHERE action='QR_ONSITE_JOIN'"))).scalar_one(), 1)
        self.did.assert_awaited_once_with(self.event.id, self.host.id, db=self.db)
        self.push.assert_awaited_once()

    async def test_free_space_and_existing_qr_content_contract(self):
        self.space.fee_policy = "무료"
        self.space.fee_amount = 0
        await self.db.commit()
        result = await self.checkin(request=EventQrCheckInRequest(qr_content=json.dumps({"qr_token": self.qr.qr_token})))
        self.assertTrue(result.participant_created)

    async def test_basic_camera_qr_link_uses_existing_checkin(self):
        with patch.object(routes.config, "APP_UNIVERSAL_LINK_BASE_URL", "https://wesharing.co.kr"), patch.object(routes.config, "QR_ENTRY_BASE_URL", ""):
            qr = await routes.get_event_runtime_qr(
                event_id=self.event.id, expires_minutes=180, refresh=False,
                user_data={"user_id": self.host.id}, db=self.db,
            )
            self.assertEqual(json.loads(qr.qr_content)["qr_token"], self.qr.qr_token)
            self.assertEqual(qr.qr_app_link, "https://wesharing.co.kr/entry/check-in#qr_token=" + self.qr.qr_token)
            request = EventQrCheckInRequest(qr_content=qr.qr_app_link)
            with self.assertRaises(HTTPException) as caught:
                await self.checkin(user=self.host, request=request)
            self.assertEqual(caught.exception.detail["code"], "HOST_QR_CHECKIN_NOT_ALLOWED")
            self.assertEqual(await self.rows_count(EventAttendanceLog), 0)

            result = await self.checkin(request=request)
            self.assertEqual(result.status, "CHECKED_IN")
            await self.checkin(request=EventQrCheckInRequest(qr_token=self.qr.qr_token))
            self.assertEqual(await self.rows_count(EventAttendanceLog), 1)

    async def test_real_did_persistence_does_not_deadlock_with_qr_policy_lock(self):
        self.host.did_id = "local-host-did"
        payment = EventPayment(event_id=self.event.id, user_id=self.host.id,
            payment_reference="local-host-payment", status="COMPLETED", final_amount=10000,
            external_payment_payload={"did_usage_proof": {"success": True, "response_body": {"vcType": "local-usage-type"}}})
        self.db.add(payment)
        await self.db.commit()
        # Exercise real DID persistence and the real PostgreSQL policy trigger;
        # only the external verification response is synthetic.
        self.did.side_effect = business.verify_usage_proof_for_event_user
        with patch.object(business, "AsyncSessionLocal", self.sessions), \
             patch.object(business.config, "DID_OUTAGE_BYPASS_ENABLED", False), \
             patch.object(business, "_verify_issued_credential", new_callable=AsyncMock, return_value={"success": True}) as external:
            result = await asyncio.wait_for(self.checkin(), 3)
        self.assertEqual(result.status, "CHECKED_IN")
        await self.db.refresh(payment)
        self.assertTrue(payment.external_payment_payload["did_usage_verify_at_entry"]["success"])
        self.assertEqual(payment.status, "COMPLETED")
        self.assertEqual(int(payment.final_amount), 10000)
        self.assertEqual(await self.rows_count(EventParticipant), 1)
        self.assertEqual(await self.rows_count(EventAttendanceLog), 1)
        external.assert_awaited_once()

    async def test_real_did_metadata_rolls_back_with_failed_checkin(self):
        self.host.did_id = "local-host-did"
        payment = EventPayment(event_id=self.event.id, user_id=self.host.id,
            payment_reference="local-host-payment", status="COMPLETED", final_amount=10000,
            external_payment_payload={"did_usage_proof": {"success": True, "response_body": {"vcType": "local-usage-type"}}})
        self.db.add(payment)
        await self.db.commit()
        payment_id = payment.id
        self.did.side_effect = business.verify_usage_proof_for_event_user
        self.push.side_effect = RuntimeError("fixture push failure")
        with patch.object(business, "AsyncSessionLocal", self.sessions), \
             patch.object(business.config, "DID_OUTAGE_BYPASS_ENABLED", False), \
             patch.object(business, "_verify_issued_credential", new_callable=AsyncMock, return_value={"success": True}):
            with self.assertRaisesRegex(RuntimeError, "fixture push failure"):
                await asyncio.wait_for(self.checkin(), 3)
        await self.db.rollback()
        payment = await self.db.get(EventPayment, payment_id)
        self.assertNotIn("did_usage_verify_at_entry", payment.external_payment_payload)
        self.assertEqual((payment.status, int(payment.final_amount)), ("COMPLETED", 10000))
        self.assertEqual(await self.rows_count(EventParticipant), 0)
        self.assertEqual(await self.rows_count(EventAttendanceLog), 0)
        self.assertEqual((await self.db.execute(text("SELECT count(*) FROM moderation_audits WHERE action='QR_ONSITE_JOIN'"))).scalar_one(), 0)

    async def test_http_request_needs_only_existing_qr_payload(self):
        import httpx
        from app.config.db import get_async_db
        from app.main import app
        from app.routes.users import get_user_from_token

        async def database():
            yield self.db
        app.dependency_overrides[get_async_db] = database
        app.dependency_overrides[get_user_from_token] = lambda: {"user_id": self.visitor.id}
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://qr-test") as client:
                response = await client.post("/api/events/runtime/qr-checkin", json={"qr_token": self.qr.qr_token})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["status"], "CHECKED_IN")
                self.assertTrue(response.json()["participant_created"])
        finally:
            app.dependency_overrides.clear()

    async def test_existing_application_checks_in_even_when_capacity_is_full(self):
        await self.participant(participant_count=3, agreed_event_policy=True)
        result = await self.checkin()
        self.assertFalse(result.participant_created)
        self.assertEqual(await self.rows_count(EventParticipant), 1)
        self.push.assert_not_awaited()

    async def test_new_walkin_respects_group_seat_count(self):
        await self.participant(self.other, participant_count=3)
        await self.assert_denied("EVENT_PARTICIPANT_LIMIT_EXCEEDED")
        self.did.assert_not_awaited()

    async def test_rejected_application_does_not_consume_seats(self):
        await self.participant(self.other, participant_count=3, application_status="REJECTED")
        self.assertTrue((await self.checkin()).participant_created)

    async def test_existing_cancelled_rejected_or_deleted_row_cannot_be_revived(self):
        row = await self.participant(application_status="CANCELLED")
        for status, deleted in (("CANCELLED", None), ("REJECTED", None), ("APPLIED", datetime.utcnow())):
            row.application_status, row.deleted_at = status, deleted
            await self.db.flush()
            await self.assert_denied("EVENT_PARTICIPATION_NOT_ACTIVE")
        self.assertEqual(await self.rows_count(EventParticipant), 1)
        self.did.assert_not_awaited()

    async def test_existing_unpaid_application_cannot_use_walkin_as_payment_bypass(self):
        participant = await self.participant()
        self.db.add(EventPayment(event_id=self.event.id, event_participant_id=participant.id, user_id=self.visitor.id, payment_reference="qr-payment-fixture", status="DRAFT"))
        await self.db.flush()
        await self.assert_denied("CONFIRMED_TRADE_REQUIRED")
        self.did.assert_not_awaited()

    async def test_new_walkin_requires_signup_and_service_consents(self):
        self.visitor.status = UserStatus.USER_INFO_PENDING
        await self.db.flush()
        await self.assert_denied("SIGNUP_INCOMPLETE")
        self.visitor.status = UserStatus.ACTIVE
        await self.db.flush()
        await self.db.execute(text("UPDATE user_term_consents SET withdrawn_at=timezone('UTC',now()) WHERE user_id=:id"), {"id": self.visitor.id})
        await self.assert_denied("REQUIRED_TERMS_CONSENT_REQUIRED")
        self.did.assert_not_awaited()

    async def test_new_walkin_respects_applicant_host_and_provider_sanctions(self):
        for user in (self.visitor, self.host, self.owner):
            await self.sanction(user)
            await self.assert_denied("ACCOUNT_ACTIVITY_RESTRICTED" if user is self.visitor else "TRANSACTION_COUNTERPARTY_RESTRICTED")
            await self.db.execute(text("DELETE FROM user_sanctions WHERE user_id=:id"), {"id": user.id})
        self.did.assert_not_awaited()

    async def test_host_block_prevents_new_walkin(self):
        case_id = (await self.db.execute(text("""INSERT INTO moderation_cases(kind,reporter_user_id,target_user_id,target_type,target_id,reason,snapshot,snapshot_hash)
            VALUES ('BLOCK',:host,:visitor,'PROFILE',:visitor,'fixture','{}','fixture') RETURNING id"""), {"host": self.host.id, "visitor": self.visitor.id})).scalar_one()
        await self.db.execute(text("INSERT INTO user_blocks(blocker_user_id,blocked_user_id,case_id) VALUES (:host,:visitor,:case)"), {"host": self.host.id, "visitor": self.visitor.id, "case": case_id})
        await self.assert_denied("BLOCK_RELATION_RESTRICTED")

    async def test_confirmed_participant_retains_existing_trade_exception_atomically(self):
        await self.participant(agreed_event_policy=True)
        await self.sanction(self.visitor)
        await self.db.execute(text("UPDATE user_term_consents SET withdrawn_at=timezone('UTC',now()) WHERE user_id=:id"), {"id": self.visitor.id})
        self.assertFalse((await self.checkin()).participant_created)
        self.assertEqual((await self.db.execute(text("SELECT count(*) FROM moderation_audits WHERE action='CONFIRMED_TRADE_EXCEPTION'"))).scalar_one(), 1)

    async def test_invalid_expired_host_private_and_unconfirmed_events_are_rejected(self):
        self.qr.expires_at = datetime.utcnow()-timedelta(seconds=1)
        await self.db.flush()
        await self.assert_denied("QR_NOT_FOUND")
        self.qr.expires_at = datetime.utcnow()+timedelta(hours=1)
        await self.db.flush()
        await self.assert_denied("HOST_QR_CHECKIN_NOT_ALLOWED", user=self.host)
        self.event.reservation_type = "SPACE_ONLY"
        await self.db.flush()
        await self.assert_denied("ONSITE_PARTICIPATION_NOT_ALLOWED")
        self.event.reservation_type = "MEETING"
        for lifecycle in ("PROPOSED", "CANCELLED", "EVENT_COMPLETED"):
            self.event.lifecycle_status = lifecycle
            await self.db.flush()
            await self.assert_denied("EVENT_CHECKIN_NOT_AVAILABLE")
        self.did.assert_not_awaited()

    async def test_failed_did_creates_no_participant_or_attendance(self):
        self.did.return_value = {"success": False}
        await self.assert_denied("DID_USAGE_PROOF_VERIFICATION_FAILED")
        self.assertEqual(await self.rows_count(EventParticipant), 0)
        self.push.assert_not_awaited()

    async def test_failed_did_does_not_commit_existing_trade_exception_audit(self):
        await self.participant(agreed_event_policy=True)
        await self.sanction(self.visitor)
        await self.db.commit()
        self.did.return_value = {"success": False}
        await self.assert_denied("DID_USAGE_PROOF_VERIFICATION_FAILED")
        await self.db.rollback()
        self.assertEqual((await self.db.execute(text("SELECT count(*) FROM moderation_audits WHERE action='CONFIRMED_TRADE_EXCEPTION'"))).scalar_one(), 0)
        self.assertEqual(await self.rows_count(EventParticipant), 1)

    async def test_duplicate_and_concurrent_scans_are_idempotent(self):
        async def scan():
            async with self.sessions() as db:
                return await self.checkin(db=db)
        results = await asyncio.wait_for(asyncio.gather(scan(), scan()), 5)
        self.assertEqual(sum(r.participant_created for r in results), 1)
        self.assertEqual(results[0].event_participant_id, results[1].event_participant_id)
        self.assertEqual(results[0].checked_in_at, results[1].checked_in_at)
        self.assertEqual(await self.rows_count(EventParticipant), 1)
        self.assertEqual(await self.rows_count(EventAttendanceLog), 1)
        self.push.assert_awaited_once()

    async def test_concurrent_walkins_cannot_take_same_last_seat(self):
        self.event.expected_participants = 1
        await self.db.commit()
        async def scan(user):
            async with self.sessions() as db:
                try:
                    return await self.checkin(db=db, user=user)
                except HTTPException as exc:
                    return exc.detail["code"]
        results = await asyncio.wait_for(asyncio.gather(scan(self.visitor), scan(self.other)), 5)
        self.assertEqual(sum(isinstance(r, str) and r == "EVENT_PARTICIPANT_LIMIT_EXCEEDED" for r in results), 1)
        self.assertEqual(await self.rows_count(EventParticipant), 1)
        self.assertEqual(await self.rows_count(EventAttendanceLog), 1)

    async def test_qr_rotation_while_waiting_for_policy_lock_is_respected(self):
        await policy_lock(self.db)
        waiting = asyncio.Event()
        async def lock(db):
            waiting.set()
            await policy_lock(db)
        async def scan():
            async with self.sessions() as db:
                try:
                    await self.checkin(db=db)
                except HTTPException as exc:
                    return exc.detail["code"]
        with patch.object(routes, "policy_lock", lock):
            pending = asyncio.create_task(scan())
            await asyncio.wait_for(waiting.wait(), 3)
            self.qr.is_active = False
            await self.db.commit()
            self.assertEqual(await asyncio.wait_for(pending, 3), "QR_NOT_FOUND")
        self.assertEqual(await self.rows_count(EventParticipant), 0)
        self.did.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
