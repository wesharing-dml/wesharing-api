"""Use only a disposable local verification_test* PostgreSQL database."""
import asyncio
import os
import unittest
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import BackgroundTasks, FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request

import app.main  # noqa: F401 -- Register ORM relationships.
from app.models import Base
from app.models.spaces import Space
from app.models.space_verifications import SpaceVerificationRequest, SpaceVerificationReview
from app.models.users import User
from app.routes import spaces as space_routes
from app.routes import space_verifications as verification_routes
from app.schemas.spaces import SpaceCreateRequest, SpaceResponse
from app.services import space_verification_policy_service as policy
from app.services import provider_management_service as providers
# 화이트라벨 배포본에는 scripts/ 가 없다 (tools/whitelabel/excluded_paths.txt)
try:
    from scripts import repair_dev_space_verification_20261016 as maintenance
except ImportError:
    maintenance = None


URL = os.getenv("SPACE_VERIFICATION_TEST_DATABASE_URL")


@unittest.skipUnless(URL, "Requires disposable local PostgreSQL")
class SpaceVerificationLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = make_url(URL)
        if url.host not in {"localhost", "127.0.0.1"} or not url.database.startswith("verification_test"):
            raise RuntimeError("Only disposable local verification_test databases are allowed")
        self.engine = create_async_engine(URL, hide_parameters=True)
        async with self.engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.db: AsyncSession = self.sessions()
        self.now = datetime.utcnow()
        owner = User(nickname="verification fixture")
        self.db.add(owner)
        await self.db.flush()
        self.space = Space(
            space_id=f"verification-{uuid.uuid4()}", name="verification fixture",
            space_type="실내", address="fixture", address_detail="fixture",
            owner_id=f"u_{owner.id}", owner_type="개인", status="completed",
            amenities={}, accessibility={}, sensors={}, rating=0, fee_policy="무료",
        )
        self.db.add(self.space)
        await self.db.flush()
        self.owner_id = owner.id
        self.space_id = self.space.id
        self.notifications = self.enterContext(patch.object(
            policy, "enqueue_space_verification_owner_failed_notification", new_callable=AsyncMock,
        ))
        self.enterContext(patch.object(policy, "enqueue_space_verification_owner_approved_notification", new_callable=AsyncMock))
        self.badges = self.enterContext(patch.object(policy, "award_verification_completed_badge", new_callable=AsyncMock))
        self.tokens = self.enterContext(patch.object(policy, "create_token", new_callable=AsyncMock))

    async def asyncTearDown(self):
        await self.db.rollback()
        await self.db.execute(delete(Space).where(Space.id == self.space_id))
        await self.db.execute(delete(User).where(User.id == self.owner_id))
        await self.db.commit()
        await self.db.close()
        await self.engine.dispose()

    async def new_request(self, *, status="REQUESTED", age_hours=25):
        request = SpaceVerificationRequest(
            space_id=self.space.id, requester_user_id=self.owner_id,
            verification_type="RELATION_BASED", status=status,
            submitted_at=self.now - timedelta(hours=age_hours),
            decided_at=self.now if status == "APPROVED" else None,
        )
        self.db.add(request)
        await self.db.flush()
        return request

    async def set_current(self, request):
        await policy.mark_space_verification_requested(self.db, verification_request=request, space=self.space)
        await self.db.flush()

    def assert_approved(self, request):
        self.assertEqual(self.space.verification_status, "APPROVED")
        self.assertTrue(self.space.is_verified)
        self.assertEqual(self.space.last_verification_request_id, request.id)
        self.assertEqual(self.space.verified_at, request.decided_at)

    async def test_old_request_expiry_cannot_erase_newer_approval(self):
        old = await self.new_request()
        newest = await self.new_request(age_hours=1)
        await self.set_current(newest)
        await policy.approve_official_space_verification(self.db, verification_request=newest, space=self.space)
        self.assertEqual(await policy.expire_stale_space_verification_requests(self.db, now=self.now), 1)
        self.assertEqual(old.status, "EXPIRED")
        self.assert_approved(newest)
        self.notifications.assert_not_awaited()
        with patch.object(providers.config, "PROVIDER_MANAGEMENT_ENABLED", True), \
             patch.object(providers, "provider_status", new_callable=AsyncMock, return_value={
                 "paid_reservations_allowed": True, "can_register_new_paid_space": True,
                 "legacy_paid_provider": False, "business": {"status": "VERIFIED"},
             }):
            await providers.assert_paid_reservation_allowed(self.db, SimpleNamespace(
                reservation_pricing_snapshot={"is_free": False, "provider_user_id": self.owner_id},
            ), self.space)

    async def test_current_pending_request_still_expires_and_notifies(self):
        current = await self.new_request()
        await self.set_current(current)
        self.assertEqual(await policy.expire_stale_space_verification_requests(self.db, now=self.now), 1)
        self.assertEqual((current.status, self.space.verification_status), ("EXPIRED", "EXPIRED"))
        self.assertFalse(self.space.is_verified)
        self.assertIsNone(self.space.verified_at)
        self.notifications.assert_awaited_once()

    async def test_expiry_preserves_explicit_reverification_requirement(self):
        current = await self.new_request()
        await self.set_current(current)
        self.space.verification_status = "NEEDS_REVERIFICATION"
        await self.db.flush()
        await policy.expire_stale_space_verification_requests(self.db, now=self.now)
        self.assertEqual(self.space.verification_status, "NEEDS_REVERIFICATION")
        self.notifications.assert_not_awaited()

    async def test_stale_review_decisions_cannot_change_newer_request_or_award_tokens(self):
        old = await self.new_request()
        newest = await self.new_request(age_hours=1)
        await self.set_current(newest)
        review = SpaceVerificationReview(reviewer_user_id=self.owner_id, decision="APPROVE")
        for operation in (
            lambda: policy.approve_space_verification(self.db, verification_request=old, review=review),
            lambda: policy.approve_official_space_verification(self.db, verification_request=old, space=self.space),
            lambda: policy.reject_space_verification(self.db, verification_request=old),
            lambda: policy.request_space_verification_changes(self.db, verification_request=old),
        ):
            with self.subTest(operation=operation):
                with self.assertRaises(HTTPException) as caught:
                    await operation()
                self.assertEqual(caught.exception.detail["code"], "SPACE_VERIFICATION_NOT_CURRENT")
                self.assertEqual(old.status, "REQUESTED")
                self.assertEqual(self.space.last_verification_request_id, newest.id)
        self.badges.assert_not_awaited()
        self.tokens.assert_not_awaited()
        self.notifications.assert_not_awaited()

    async def test_current_relation_approval_and_repeated_decision(self):
        current = await self.new_request(age_hours=1)
        await self.set_current(current)
        review = SpaceVerificationReview(reviewer_user_id=self.owner_id, decision="APPROVE", endorsement_opt_in=False)
        await policy.approve_space_verification(self.db, verification_request=current, review=review)
        self.assert_approved(current)
        with self.assertRaises(HTTPException):
            await policy.reject_space_verification(self.db, verification_request=current)
        self.assert_approved(current)
        self.tokens.assert_awaited_once()

    async def test_current_rejection_and_request_changes(self):
        for decision, expected in ((policy.request_space_verification_changes, "IN_REVIEW"), (policy.reject_space_verification, "REJECTED")):
            current = await self.new_request(age_hours=1)
            await self.set_current(current)
            await decision(self.db, verification_request=current)
            self.assertEqual((self.space.verification_status, current.status), (expected, expected))
            self.assertFalse(self.space.is_verified)

    async def test_official_create_registers_latest_request_before_each_ocr_outcome(self):
        for outcome, expected in (("APPROVED", "APPROVED"), ("REJECTED", "REJECTED"), ("CONFIG_REQUIRED", "IN_REVIEW")):
            self.space.is_verified = False
            self.space.verification_status = "UNVERIFIED"
            self.space.verified_at = None
            await self.db.flush()
            with self.subTest(outcome=outcome), \
                 patch.object(verification_routes, "_parse_create_request", new_callable=AsyncMock, return_value=SimpleNamespace(verification_type="OFFICIAL", request_note=None)), \
                 patch.object(verification_routes, "_upload_verification_files", new_callable=AsyncMock, return_value=([{"key": "fixture"}], [])), \
                 patch.object(verification_routes, "review_official_space_verification_documents", new_callable=AsyncMock, return_value={"status": outcome}), \
                 patch.object(verification_routes, "_request_response", side_effect=lambda row, **kwargs: row.status):
                result = await verification_routes.create_space_verification_request(
                    space_id=self.space.id, http_request=Request({"type": "http", "method": "POST", "path": "/fixture", "headers": []}),
                    data=None, verification_type=None, request_note=None, attachment_files=None,
                    user_data={"user_id": self.owner_id}, db=self.db,
                )
                self.assertEqual(result, expected)
                self.assertEqual(self.space.verification_status, expected)

    @unittest.skipIf(maintenance is None, "scripts/ excluded from whitelabel distribution")
    async def test_repair_preserves_approval_history_is_idempotent_and_refuses_changed_state(self):
        old = await self.new_request(status="EXPIRED")
        old.decided_at = self.now + timedelta(hours=1)
        approved = await self.new_request(status="APPROVED", age_hours=1)
        self.space.verification_status = "EXPIRED"
        self.space.last_verification_request_id = old.id
        reviewer = User(nickname="repair reviewer fixture")
        self.db.add(reviewer)
        await self.db.flush()
        self.db.add(SpaceVerificationReview(
            verification_request_id=approved.id, reviewer_user_id=reviewer.id, decision="APPROVE",
        ))
        await self.db.flush()
        with patch.object(maintenance, "TARGETS", ((self.space.id, old.id, approved.id),)):
            self.assertFalse((await maintenance.repair(self.db))["spaces"][0]["applied"])
            await self.db.refresh(self.space)
            self.assertEqual(self.space.verification_status, "EXPIRED")
            self.assertTrue((await maintenance.repair(self.db, apply=True))["spaces"][0]["applied"])
            await self.db.refresh(self.space)
            self.assert_approved(approved)
            self.assertTrue((await maintenance.repair(self.db, apply=True))["spaces"][0]["already_repaired"])
            count = (await self.db.execute(text("SELECT count(*) FROM provider_audit_logs WHERE record_type='spaces' AND record_id=:id"), {"id": self.space.id})).scalar_one()
            self.assertEqual(count, 1)
            self.assertEqual((old.status, approved.status), ("EXPIRED", "APPROVED"))
            self.space.verification_status = "NEEDS_REVERIFICATION"
            await self.db.flush()
            with self.assertRaisesRegex(RuntimeError, "space_state_changed_do_not_override"):
                await maintenance.repair(self.db, apply=True)

    async def test_worker_refreshes_snapshot_after_concurrent_approval(self):
        old = await self.new_request()
        await self.set_current(old)
        await self.db.commit()
        async with self.sessions() as reviewer:
            await reviewer.execute(select(Space).where(Space.id == self.space.id).with_for_update())
            newest = SpaceVerificationRequest(
                space_id=self.space.id, requester_user_id=self.owner_id,
                verification_type="RELATION_BASED", status="APPROVED",
                submitted_at=self.now, decided_at=self.now,
            )
            reviewer.add(newest)
            await reviewer.flush()
            locked_space = await reviewer.get(Space, self.space.id)
            locked_space.is_verified = True
            locked_space.verification_status = "APPROVED"
            locked_space.verified_at = newest.decided_at
            locked_space.last_verification_request_id = newest.id
            await reviewer.flush()
            # The worker has already read the old projection and must wait for the lock.
            pending = asyncio.create_task(policy.expire_stale_space_verification_requests(self.db, now=self.now))
            await asyncio.sleep(0.1)
            self.assertFalse(pending.done())
            await reviewer.commit()
            self.assertEqual(await asyncio.wait_for(pending, 3), 1)
            self.assert_approved(newest)
            self.notifications.assert_not_awaited()

    async def test_worker_skips_request_approved_after_candidates_were_loaded(self):
        current = await self.new_request()
        await self.set_current(current)
        await self.db.commit()
        async with self.sessions() as reviewer:
            other = await reviewer.get(SpaceVerificationRequest, current.id)
            await policy.approve_official_space_verification(reviewer, verification_request=other, space=self.space)
            pending = asyncio.create_task(policy.expire_stale_space_verification_requests(self.db, now=self.now))
            await asyncio.sleep(0.1)
            self.assertFalse(pending.done())
            await reviewer.commit()
            self.assertEqual(await asyncio.wait_for(pending, 3), 0)
            self.assert_approved(current)
            self.notifications.assert_not_awaited()

    async def invoke_update(self, payload):
        async def local_db():
            yield self.db
        with patch.object(space_routes, "get_async_db", local_db), \
             patch.object(space_routes, "_parse_space_request_from_http", new_callable=AsyncMock, return_value=SpaceCreateRequest(**payload)), \
             patch.object(space_routes, "_require_space_owner_did_verified", new_callable=AsyncMock), \
             patch.object(space_routes, "_fill_coordinate_from_address_if_needed", new_callable=AsyncMock), \
             patch.object(space_routes, "_validate_required_merged", return_value=[]), \
             patch.object(space_routes, "_space_has_active_images", return_value=True), \
             patch.object(space_routes.provider_management, "assert_paid_space_setup", new_callable=AsyncMock), \
             patch.object(space_routes, "_has_duplicate_completed_address", new_callable=AsyncMock, return_value=False), \
             patch.object(space_routes, "_space_assets_payload", return_value=[]), \
             patch.object(space_routes, "sync_space_to_apind", new_callable=AsyncMock):
            return await space_routes.update_space(
                id=self.space.id, background_tasks=BackgroundTasks(),
                http_request=Request({"type": "http", "method": "PATCH", "path": "/fixture", "headers": []}),
                data=None, image_files=None, user_data={"user_id": self.owner_id}, db=self.db,
            )

    async def test_no_op_and_real_space_edits_preserve_existing_approval(self):
        current = await self.new_request(age_hours=1)
        await self.set_current(current)
        await policy.approve_official_space_verification(self.db, verification_request=current, space=self.space)
        await self.db.flush()
        self.assertTrue((await self.invoke_update({"name": self.space.name})).success)
        self.assert_approved(current)
        self.assertTrue((await self.invoke_update({"address_detail": "changed fixture"})).success)
        self.assert_approved(current)
        self.assertTrue((await self.invoke_update({"name": "changed name", "address": "changed address", "memory_narrative": "changed description"})).success)
        self.assert_approved(current)
        await self.db.refresh(current)
        self.assertEqual(current.status, "APPROVED")

    async def invoke_verification(self, user_id=None):
        return await verification_routes.create_space_verification_request(
            space_id=self.space.id,
            http_request=Request({"type": "http", "method": "POST", "path": "/fixture", "headers": []}),
            data='{"verification_type":"RELATION_BASED"}', verification_type=None,
            request_note=None, attachment_files=None,
            user_data={"user_id": self.owner_id if user_id is None else user_id}, db=self.db,
        )

    async def test_registered_space_can_request_verification_and_resubmit_after_changes(self):
        for state in ("UNVERIFIED", "REJECTED", "EXPIRED", "IN_REVIEW", "NEEDS_REVERIFICATION"):
            self.space.verification_status = state
            await self.db.flush()
            result = await self.invoke_verification()
            self.assertEqual((result.space_id, result.status), (self.space.id, "REQUESTED"))
            self.assertEqual(self.space.last_verification_request_id, result.id)
            self.assertEqual(self.space.status, "completed")

    async def test_approved_space_cannot_be_reset_by_a_new_verification_request(self):
        current = await self.new_request(age_hours=1)
        await self.set_current(current)
        await policy.approve_official_space_verification(self.db, verification_request=current, space=self.space)
        await self.db.flush()
        with patch.object(verification_routes, "_upload_verification_files", new_callable=AsyncMock) as upload:
            with self.assertRaises(HTTPException) as caught:
                await self.invoke_verification()
            self.assertEqual(caught.exception.detail["code"], "SPACE_ALREADY_VERIFIED")
            upload.assert_not_awaited()
        self.assert_approved(current)
        requests = list((await self.db.execute(select(SpaceVerificationRequest).where(SpaceVerificationRequest.space_id == self.space.id))).scalars())
        self.assertEqual(len(requests), 1)

    async def test_nonowner_cannot_request_registered_space_verification(self):
        with self.assertRaises(HTTPException) as caught:
            await self.invoke_verification(user_id=self.owner_id + 100000)
        self.assertEqual(caught.exception.detail["code"], "SPACE_VERIFICATION_OWNER_REQUIRED")

    async def test_registered_space_http_request_and_latest_contract(self):
        app = FastAPI()
        app.include_router(verification_routes.router, prefix="/api")
        app.dependency_overrides[verification_routes.get_user_from_token] = lambda: {"user_id": self.owner_id}
        async def db_override():
            yield self.db
        app.dependency_overrides[verification_routes.get_async_db] = db_override
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://fixture") as client:
            path = f"/api/spaces/{self.space.id}/verification-requests"
            response = await client.post(path, data={"verification_type": "RELATION_BASED"})
            self.assertEqual(response.status_code, 201, response.text)
            request_id = response.json()["id"]
            latest = await client.get(path + "/latest")
            self.assertEqual(latest.status_code, 200, latest.text)
            self.assertEqual(latest.json()["id"], request_id)
            self.assertEqual(latest.json()["status"], "REQUESTED")
            row = await self.db.get(SpaceVerificationRequest, request_id)
            await policy.approve_official_space_verification(self.db, verification_request=row, space=self.space)
            await self.db.commit()
            response = await client.post(path, data={"verification_type": "RELATION_BASED"})
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(response.json()["detail"]["code"], "SPACE_ALREADY_VERIFIED")
            self.assert_approved(row)


class SpaceVerificationActionTests(unittest.TestCase):
    def test_existing_space_action_matches_verification_state(self):
        for verified, state, expected in (
            (True, "APPROVED", False), (True, None, False), (False, "APPROVED", False),
            (False, "REQUESTED", False), (False, "UNVERIFIED", True),
            (False, "IN_REVIEW", True), (False, "REJECTED", True),
            (False, "EXPIRED", True), (False, "NEEDS_REVERIFICATION", True),
        ):
            with self.subTest(verified=verified, state=state):
                response = SpaceResponse(id=1, space_id="fixture", status="completed", name="fixture",
                    space_type="실내", address="fixture", rating=0,
                    is_verified=verified, verification_status=state)
                self.assertEqual(response.verification_request_available, expected)
                self.assertEqual(response.verification_request_endpoint,
                    "/api/spaces/1/verification-requests" if expected else None)


if __name__ == "__main__":
    unittest.main()
