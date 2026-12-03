"""Run the mobile light-review route against disposable PostgreSQL policy guards."""

import asyncio
import importlib.util
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, select, update
from sqlalchemy.exc import DBAPIError

from app.config.db import get_async_db
from app.main import app
from app.models.event_deliberations import EventDeliberation
from app.models.events import Event
from app.models.push_notifications import PushNotification
from app.models.term_revisions import TermRevision
from app.models.user_term_consents import UserTermConsent
from app.routes import deliberations
from app.routes.users import generate_jwt_token
from tests import test_qr_onsite_participation as fixtures


@unittest.skipUnless(os.getenv("QR_CHECKIN_TEST_DATABASE_URL"), "Requires disposable local PostgreSQL")
class LightReviewConsentTests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = fixtures.QrOnsiteParticipationTests.asyncTearDown
    sanction = fixtures.QrOnsiteParticipationTests.sanction

    @classmethod
    def setUpClass(cls):
        fixtures.QrOnsiteParticipationTests.setUpClass.__func__(cls)
        spec = importlib.util.spec_from_file_location(
            "light_rework_migration", "alembic/versions/20261112120000_light_rework_earlier_terms.py",
        )
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        engine = create_engine(os.environ["QR_CHECKIN_TEST_DATABASE_URL"].replace("+asyncpg", ""))
        try:
            with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
                migration.downgrade()
                migration.upgrade()
        finally:
            engine.dispose()

    async def asyncSetUp(self):
        await fixtures.QrOnsiteParticipationTests.asyncSetUp(self)
        start = datetime.utcnow() + timedelta(days=1)
        event = Event(
            space_id=self.space.id, proposer_id=self.host.id, activity_date=start.date().isoformat(),
            activity_start_at=start, activity_end_at=start + timedelta(hours=1),
            title="fixture", expected_participants=3, status="light_deliberation_required",
            lifecycle_status="DELIBERATION_IN_PROGRESS", proposal_check_status="LIGHT_DELIBERATION",
        )
        self.db.add(event)
        await self.db.flush()
        review = EventDeliberation(
            event_id=event.id, proposer_id=self.host.id, space_id=self.space.id,
            status="IN_REVIEW", proposal_content="fixture",
            approval_context={"light_adjustment": {"proposer_submission": {}}},
        )
        notice = PushNotification(
            user_id=self.owner.id, title="fixture", body="fixture", notification_type="EVENT_STATUS_CHANGED",
            payload={"event_id": event.id, "action_code": "LIGHT_REVIEW_REQUIRED"},
        )
        self.db.add_all([review, notice])
        await self.db.commit()
        self.event_id, self.review_id, self.notice_id = event.id, review.id, notice.id
        self.owner_id, self.proposer_id = self.owner.id, self.host.id
        self.token = generate_jwt_token(self.owner_id, "light-review-fixture@example.invalid")
        self.proposer_token = generate_jwt_token(self.proposer_id, "light-review-proposer@example.invalid")

        async def test_db():
            async with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_async_db: test_db}))
        self.enterContext(patch.object(deliberations, "get_async_db", test_db))
        self.enterContext(patch("app.middlewares.auth.AuthMiddleware._verify_did_token", new_callable=AsyncMock, return_value=None))
        self.enterContext(patch.object(deliberations, "evaluate_award_and_notify_badges", new_callable=AsyncMock))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://fixture")
        self.addAsyncCleanup(self.client.aclose)

    async def withdraw(self, user_id):
        await self.db.execute(update(UserTermConsent).where(UserTermConsent.user_id == user_id)
                              .values(withdrawn_at=datetime.utcnow()))
        await self.db.commit()

    async def submit(self, decision="rework_required"):
        return await self.client.patch(
            f"/api/deliberations/{self.review_id}/light-review",
            headers={"Authorization": f"Bearer {self.token}"},
            json={"decision": decision, "review_comment": "다시 검토해 주세요."},
        )

    async def publish_revision(self, *, earlier_event):
        day = (datetime.utcnow() + timedelta(hours=9)).date()
        midnight_utc = datetime.combine(day, datetime.min.time()) - timedelta(hours=9)
        created_at = midnight_utc + timedelta(seconds=-1 if earlier_event else 0)
        await self.db.execute(update(Event).where(Event.id == self.event_id).values(created_at=created_at))
        revisions = []
        for term in self.terms:
            revision = TermRevision(
                term_id=term.id, revision_number=2, title="current fixture", content="current fixture",
                metadata_json={"version": "1.2", "effective_at": day.isoformat()}, document_hash="b" * 64,
                change_reason="fixture", changed_by="fixture", created_at=datetime.utcnow(),
            )
            self.db.add(revision)
            revisions.append((term.term_key, revision))
        await self.db.commit()
        payload = {
            "term_keys": [key for key, _ in revisions],
            "expected_revision_ids": {key: revision.id for key, revision in revisions},
        }
        owner_response = await self.client.post("/api/terms/consents", headers={"Authorization": f"Bearer {self.token}"}, json=payload)
        self.assertIn("items", owner_response.json())
        return payload

    async def state(self):
        async with self.sessions() as db:
            event = await db.get(Event, self.event_id)
            review = await db.get(EventDeliberation, self.review_id)
            notice = await db.get(PushNotification, self.notice_id)
            sent = (await db.execute(select(PushNotification).where(
                PushNotification.user_id == self.proposer_id,
                PushNotification.payload["event_id"].astext == str(self.event_id),
            ))).scalars().all()
            return (event.lifecycle_status, review.status,
                    review.approval_context["light_adjustment"].get("owner_review"),
                    notice.payload.get("action_completed"), [n.action_code for n in sent])

    async def test_proposer_consent_guard_returns_distinct_code_and_rolls_back(self):
        await self.withdraw(self.proposer_id)
        response = await self.submit()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"success": False, "code": "PROPOSER_TERMS_CONSENT_REQUIRED",
            "content": "모임 제안자가 필수 약관 확인을 완료한 후 다시 제출해 주세요."})
        self.assertEqual(await self.state(), ("DELIBERATION_IN_PROGRESS", "IN_REVIEW", None, None, []))

    async def test_owner_missing_consent_keeps_own_account_error(self):
        await self.withdraw(self.owner_id)
        response = await self.submit()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["code"], "REQUIRED_TERMS_CONSENT_REQUIRED")
        self.assertEqual(await self.state(), ("DELIBERATION_IN_PROGRESS", "IN_REVIEW", None, None, []))

    async def test_other_postgres_42501_is_not_converted_to_consent_error(self):
        await self.publish_revision(earlier_event=True)
        await self.sanction(self.host)
        await self.db.commit()
        response = await self.submit()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["code"], "INTERNAL_SERVER_ERROR")
        self.assertEqual(await self.state(), ("DELIBERATION_IN_PROGRESS", "IN_REVIEW", None, None, []))

    async def test_consented_rework_saves_reason_and_enqueues_notification(self):
        response = await self.submit()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "REWORK_REQUIRED")
        lifecycle, status, review, notice_closed, actions = await self.state()
        self.assertEqual((lifecycle, status), ("LIGHT_DELIBERATION_REQUIRED", "REWORK_REQUIRED"))
        self.assertEqual(review["review_comment"], "다시 검토해 주세요.")
        self.assertTrue(notice_closed)
        self.assertEqual(actions, ["LIGHT_REVIEW_REWORK_REQUIRED"])

    async def test_earlier_proposal_can_receive_rework_and_resume_after_consent(self):
        payload = await self.publish_revision(earlier_event=True)
        self.assertEqual((await self.submit("approve")).json()["code"], "PROPOSER_TERMS_CONSENT_REQUIRED")
        requests = await asyncio.gather(self.submit(), self.submit())
        self.assertEqual([response.json()["status"] for response in requests], ["REWORK_REQUIRED", "REWORK_REQUIRED"])
        self.assertEqual((await self.state())[-1], ["LIGHT_REVIEW_REWORK_REQUIRED"])

        headers = {"Authorization": f"Bearer {self.proposer_token}"}
        target = f"/api/deliberations/events/{self.event_id}/light-review/proposal-view"
        response = (await self.client.get(target, headers=headers)).json()
        self.assertEqual(response["code"], "REQUIRED_TERMS_CONSENT_REQUIRED")
        self.assertEqual(response["status_endpoint"], "/api/terms/me/status")
        submit_path = f"/api/deliberations/{self.review_id}/light-adjustment"
        blocked = await self.client.patch(submit_path, headers=headers, json={})
        self.assertEqual(blocked.json()["code"], "REQUIRED_TERMS_CONSENT_REQUIRED")

        status = await self.client.get("/api/terms/me/status", headers=headers)
        self.assertTrue(status.json()["required_consent_missing"])
        consent = await self.client.post("/api/terms/consents", headers=headers, json=payload)
        self.assertIn("items", consent.json())
        response = (await self.client.get(target, headers=headers)).json()
        self.assertEqual(response["rework_reason"], "다시 검토해 주세요.")
        self.assertTrue(response["can_submit_light_adjustment"])
        resubmission = await self.client.patch(submit_path, headers=headers, json={"proposal_content": "수정안"})
        self.assertEqual(resubmission.json()["status"], "IN_REVIEW")

    async def test_proposal_on_effective_day_still_requires_current_consent(self):
        await self.publish_revision(earlier_event=False)
        self.assertEqual((await self.submit()).json()["code"], "PROPOSER_TERMS_CONSENT_REQUIRED")
        self.assertEqual(await self.state(), ("DELIBERATION_IN_PROGRESS", "IN_REVIEW", None, None, []))

    async def test_earlier_proposal_requires_active_earlier_consent(self):
        await self.publish_revision(earlier_event=True)
        await self.withdraw(self.proposer_id)
        self.assertEqual((await self.submit()).json()["code"], "PROPOSER_TERMS_CONSENT_REQUIRED")
        self.assertEqual(await self.state(), ("DELIBERATION_IN_PROGRESS", "IN_REVIEW", None, None, []))

    async def test_earlier_proposal_cannot_change_status_without_recorded_provider_review(self):
        await self.publish_revision(earlier_event=True)
        with self.assertRaises(DBAPIError) as exc:
            await self.db.execute(update(Event).where(Event.id == self.event_id)
                                  .values(lifecycle_status="LIGHT_DELIBERATION_REQUIRED"))
        self.assertEqual(exc.exception.orig.__cause__.message, "REQUIRED_TERMS_CONSENT_REQUIRED")
        await self.db.rollback()
        self.assertEqual(await self.state(), ("DELIBERATION_IN_PROGRESS", "IN_REVIEW", None, None, []))

    async def test_cancellation_and_rework_serialize_on_the_same_proposal(self):
        await self.publish_revision(earlier_event=True)
        headers = {"Authorization": f"Bearer {self.proposer_token}"}
        with (
            patch("app.routes.events.revoke_usage_proofs_for_event", new_callable=AsyncMock),
            patch("app.services.event_cancellation_notice_service.notify_cancellation", new_callable=AsyncMock),
        ):
            rework, cancelled = await asyncio.gather(
                self.submit(),
                self.client.post(f"/api/events/{self.event_id}/cancel", headers=headers, json={}),
            )
        rework_result = rework.json()
        self.assertIn(rework_result.get("status") or rework_result.get("code"),
                      {"REWORK_REQUIRED", "NOT_LIGHT_DELIBERATION"})
        self.assertEqual(cancelled.json()["lifecycle_status"], "CANCELLED")
        self.assertEqual((await self.state())[:2], ("CANCELLED", "CANCELLED"))
