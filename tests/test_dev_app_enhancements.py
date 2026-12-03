"""App booking and notification regressions against disposable PostgreSQL."""

import os
import unittest
from datetime import datetime

from sqlalchemy import select, update

from app.models.event_deliberations import EventDeliberation
from app.models.events import Event
from app.models.push_notifications import PushNotification
from app.models.space_calendar_entries import SpaceCalendarEntry
from app.models.users import User
from app.routes.users import generate_jwt_token
from tests import test_light_review_consent as fixtures


@unittest.skipUnless(os.getenv("QR_CHECKIN_TEST_DATABASE_URL"), "Requires disposable local PostgreSQL")
class DevAppEnhancementTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.LightReviewConsentTests.setUpClass.__func__)
    asyncSetUp = fixtures.LightReviewConsentTests.asyncSetUp
    asyncTearDown = fixtures.LightReviewConsentTests.asyncTearDown
    sanction = fixtures.LightReviewConsentTests.sanction

    @staticmethod
    def headers(token):
        return {"Authorization": f"Bearer {token}"}

    async def notifications(self, user_id, action_code):
        async with self.sessions() as db:
            result = await db.execute(select(PushNotification).where(
                PushNotification.user_id == user_id,
                PushNotification.payload["event_id"].astext == str(self.event_id),
                PushNotification.payload["action_code"].astext == action_code,
            ))
            return list(result.scalars())

    async def reject(self):
        return await self.client.post(
            f"/api/deliberations/{self.review_id}/reject",
            headers=self.headers(self.token),
            json={"reject_reason": "테스트 거절 사유"},
        )

    async def proposal(self, token):
        return await self.client.get(
            f"/api/deliberations/events/{self.event_id}/light-review/proposal-view",
            headers=self.headers(token),
        )

    async def test_space_use_rejection_enqueues_one_notice_visible_to_proposer(self):
        response = await self.reject()
        self.assertEqual(response.json().get("status"), "REJECTED", response.json())
        self.assertFalse((await self.reject()).json()["success"])
        notices = await self.notifications(self.proposer_id, "EVENT_SPACE_USAGE_REJECTED")
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].target_endpoint, f"/api/events/{self.event_id}")
        response = await self.client.get("/api/notifications/me", headers=self.headers(self.proposer_token))
        self.assertIn(notices[0].id, [item["id"] for item in response.json()["items"]])

    async def test_general_rejection_enqueues_one_result_notice(self):
        await self.db.execute(update(Event).where(Event.id == self.event_id).values(
            status="deliberation_requested", proposal_check_status="GENERAL_DELIBERATION",
        ))
        await self.db.execute(update(EventDeliberation).where(EventDeliberation.id == self.review_id).values(
            status="PROVIDER_DECISION_PENDING", approval_context={"selected_option": {"option": "A"}},
        ))
        await self.db.commit()
        url = f"/api/deliberations/{self.review_id}/provider-decision"
        data = {"decision": "REJECT"}
        response = await self.client.post(url, headers=self.headers(self.token), json=data)
        self.assertEqual(response.json().get("status"), "REJECTED", response.json())
        response = await self.client.post(url, headers=self.headers(self.token), json=data)
        self.assertFalse(response.json()["success"])
        notices = await self.notifications(self.proposer_id, "GENERAL_DELIBERATION_FINALIZED")
        self.assertEqual(len(notices), 1)
        self.assertIn("전체 거절", notices[0].body)

    async def test_original_submission_notice_opens_after_rejection_without_actions(self):
        # Use the actual submission route to capture the server's saved notification target.
        response = await self.client.patch(
            f"/api/deliberations/{self.review_id}/light-adjustment",
            headers=self.headers(self.proposer_token),
            json={"proposed_adjustments": [], "proposal_content": "테스트 제안 내용"},
        )
        self.assertEqual(response.json().get("status"), "IN_REVIEW", response.json())
        notices = await self.notifications(self.owner_id, "LIGHT_REVIEW_REQUIRED")
        notice = next(item for item in notices if item.target_endpoint)
        self.assertEqual(notice.target_params, {"event_id": self.event_id})
        open_before = await self.client.get(notice.target_endpoint, headers=self.headers(self.token))
        self.assertTrue(open_before.json()["can_review_light_adjustment"])
        self.assertEqual((await self.reject()).json().get("status"), "REJECTED")
        open_after = await self.client.get(notice.target_endpoint, headers=self.headers(self.token))
        self.assertEqual(open_after.json().get("proposal_comment"), "테스트 제안 내용", open_after.json())
        self.assertEqual(open_after.json()["rejection_reason"], "테스트 거절 사유")
        self.assertEqual(open_after.json()["next_step_for_viewer"], "NONE")
        for field in ("can_review_light_adjustment", "can_submit_light_adjustment", "can_reject_space_usage"):
            self.assertFalse(open_after.json()[field])
        outsider = generate_jwt_token(self.other.id, "synthetic-outsider@example.invalid")
        self.assertEqual((await self.proposal(outsider)).json()["code"], "LIGHT_REVIEW_PROPOSAL_FORBIDDEN")

    async def test_saved_approved_proposal_remains_visible_and_general_route_is_distinct(self):
        await self.db.execute(update(Event).where(Event.id == self.event_id).values(
            status="risk_completed", lifecycle_status="PAYMENT_PENDING",
        ))
        await self.db.execute(update(EventDeliberation).where(EventDeliberation.id == self.review_id).values(
            status="COMPLETED", approval_context={"light_adjustment": {"proposer_submission": {}}},
        ))
        await self.db.commit()
        self.assertEqual((await self.proposal(self.token)).json().get("next_step_for_viewer"), "NONE")
        await self.db.execute(update(Event).where(Event.id == self.event_id).values(
            proposal_check_status="GENERAL_DELIBERATION",
        ))
        await self.db.commit()
        self.assertEqual((await self.proposal(self.token)).json()["code"], "GENERAL_DELIBERATION_ROUTE_REQUIRED")

    async def test_occupied_windows_include_bookings_blocks_and_legacy_without_private_fields(self):
        async def reservation(day, status):
            event = Event(
                space_id=self.space.id, proposer_id=self.host.id, title="fixture private title",
                activity_start_at=datetime(2099, 11, day, 1), activity_end_at=datetime(2099, 11, day, 2),
                activity_date=f"2099-11-{day:02d}", expected_participants=3,
                status="cancelled" if status == "CANCELLED" else "payment_completed", lifecycle_status=status,
            )
            self.db.add(event)
            await self.db.flush()
            return event

        for day, status, active in ((16, "PAYMENT_COMPLETED", True), (17, "CANCELLED", True), (18, "PAYMENT_COMPLETED", False)):
            event = await reservation(day, status)
            self.db.add(SpaceCalendarEntry(space_id=self.space.id, event_id=event.id, entry_type="BOOKING",
                                           start_at=event.activity_start_at, end_at=event.activity_end_at, is_active=active))
        await reservation(19, "PAYMENT_COMPLETED")
        self.db.add(SpaceCalendarEntry(
            space_id=self.space.id, entry_type="OWNER_BLOCK", reason="fixture private reason",
            start_at=datetime(2099, 11, 19, 15), end_at=datetime(2099, 11, 20, 15),
        ))
        await self.db.commit()
        path = f"/api/spaces/{self.space.id}/occupied-windows"
        params = {"from_date": "2099-11-16", "to_date": "2099-11-20"}
        response = await self.client.get(path, params=params)
        self.assertEqual(response.json(), {"timezone": "Asia/Seoul", "windows": [
            {"start_at": "2099-11-16T10:00:00+09:00", "end_at": "2099-11-16T11:00:00+09:00"},
            {"start_at": "2099-11-19T10:00:00+09:00", "end_at": "2099-11-19T11:00:00+09:00"},
            {"start_at": "2099-11-20T00:00:00+09:00", "end_at": "2099-11-21T00:00:00+09:00"},
        ]})
        invalid = await self.client.get(path, params={**params, "to_date": "2099-12-31"})
        self.assertEqual(invalid.json()["code"], "INVALID_DATE_RANGE")
        await self.db.execute(update(User).where(User.id == self.owner_id).values(deleted_at=datetime.utcnow()))
        await self.db.commit()
        self.assertEqual((await self.client.get(path, params=params)).json()["code"], "SPACE_NOT_FOUND")
