"""API regressions against disposable PostgreSQL for contact, booking and early closure."""
import asyncio
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

from sqlalchemy import select, update

from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_participants import EventParticipant
from app.models.events import Event
from app.models.push_notifications import PushNotification
from app.models.space_calendar_entries import SpaceCalendarEntry
from app.models.spaces import Space
from app.models.space_rule_sets import SpaceRuleSet
from app.models.user_term_consents import UserTermConsent
from app.models.users import User
from app.routes import events, users
from app.routes.users import generate_jwt_token
from app.services.event_lifecycle_service import apply_scheduled_event_open_close
from app.services.space_calendar_service import find_calendar_conflict
from tests import test_light_review_consent as fixtures


@unittest.skipUnless(os.getenv("QR_CHECKIN_TEST_DATABASE_URL"), "requires disposable PostgreSQL")
class ConfirmedAppDevelopmentTests(unittest.IsolatedAsyncioTestCase):
    setUpClass = classmethod(fixtures.LightReviewConsentTests.setUpClass.__func__)
    asyncSetUp = fixtures.LightReviewConsentTests.asyncSetUp
    asyncTearDown = fixtures.LightReviewConsentTests.asyncTearDown

    @staticmethod
    def h(token):
        return {"Authorization": f"Bearer {token}"}

    def token_for(self, user):
        return generate_jwt_token(user.id, "synthetic@example.invalid")

    async def update_my_profile(self, token, data):
        return await self.client.put("/api/users/me", headers=self.h(token), json=data)

    async def set_contact(self, user):
        await self.db.execute(update(User).where(User.id == user.id).values(
            real_name="테스트 예약자", phone_number="01012345678", email="synthetic@example.invalid",
        ))
        await self.db.commit()

    async def test_reconsent_and_missing_profile_are_independent(self):
        async def get_status():
            return (await self.client.get("/api/terms/me/status", headers=self.h(self.proposer_token))).json()

        initial = await get_status()
        self.assertFalse(initial["required_consent_missing"], initial)
        self.assertFalse(initial["onboarding_complete"], initial)
        self.assertCountEqual(initial["missing_profile_fields"], ["real_name", "phone_number", "email"])
        with patch.object(users, "get_async_db", self.app_db):
            invalid = await self.update_my_profile(self.proposer_token, {"phone_number": "bad-number"})
            self.assertEqual(invalid.json()["code"], "INVALID_REQUEST")
            self.assertNotIn("bad-number", invalid.text)
            update_response = await self.update_my_profile(self.proposer_token, {
                "real_name": "테스트 예약자", "phone_number": "010-1234-5678", "contact_email": "synthetic@example.com",
            })
        self.assertEqual(update_response.json().get("phone_number"), "01012345678", update_response.json())
        after = await get_status()
        self.assertTrue(after["onboarding_complete"], after)
        self.assertEqual(after["missing_profile_fields"], [])
        async with self.sessions() as s:
            u = await s.get(User, self.host.id)
            self.assertIsNone(u.email)
            self.assertEqual(u.contact_email, "synthetic@example.com")
            rows = (await s.execute(select(UserTermConsent.id).where(UserTermConsent.user_id == u.id))).scalars().all()
            self.assertEqual(len(rows), 2)

    async def app_db(self):
        async with self.sessions() as session:
            yield session

    async def test_signup_requires_phone(self):
        await self.set_contact(self.host)
        await self.db.execute(update(User).where(User.id == self.host.id).values(
            status="USER_INFO_PENDING", phone_number=None,
        ))
        await self.db.commit()
        with patch.object(users, "get_async_db", self.app_db), patch.object(
            users, "issue_signup_membership_proof", new_callable=AsyncMock,
        ):
            result = await self.update_my_profile(self.proposer_token, {"complete_signup": True, "age_over_14_confirmed": True})
            self.assertEqual(result.json().get("code"), "CONTACT_PROFILE_REQUIRED", result.json())
            result = await self.update_my_profile(self.proposer_token, {
                "complete_signup": True, "age_over_14_confirmed": True, "phone_number": "01012345678",
            })
        self.assertEqual(result.json().get("status"), "ACTIVE", result.json())

    async def test_application_populates_status_and_uses_saved_profile(self):
        await self.set_contact(self.visitor)
        token = self.token_for(self.visitor)
        self.enterContext(patch.object(events, "get_async_db", self.app_db))
        url = f"/api/events/{self.event.id}"
        payload = {"agreed_event_policy": True, "applicant_contact": "01099999999"}
        response = await self.client.post(url + "/participants", headers=self.h(token), json=payload)
        self.assertEqual(response.status_code, 201)
        self.assertNotIn("code", response.json(), response.json())
        duplicate = (await self.client.post(url + "/participants", headers=self.h(token), json=payload)).json()
        self.assertEqual(duplicate["code"], "ALREADY_PARTICIPANT")
        self.assertEqual((await self.client.get(url, headers=self.h(token))).json()["my_application_status"], "APPLIED")
        self.assertIsNone((await self.client.get(url, headers=self.h(self.token_for(self.other)))).json()["my_application_status"])
        async with self.sessions() as s:
            record = (await s.execute(select(EventParticipant).where(EventParticipant.event_id == self.event.id))).scalar_one()
            self.assertEqual(record.applicant_contact_snapshot["contact"], "01012345678")
            self.assertEqual(record.applicant_contact_snapshot["real_name"], "테스트 예약자")
        await self.db.execute(update(EventParticipant).where(EventParticipant.event_id == self.event.id).values(application_status="CANCELLED"))
        await self.db.commit()
        self.assertEqual((await self.client.get(url, headers=self.h(token))).json()["my_application_status"], "CANCELLED")

    async def test_meeting_and_space_only_store_contact_at_creation(self):
        await self.set_contact(self.host)
        await self.db.execute(update(Space).where(Space.id == self.space.id).values(fee_policy="무료", fee_amount=0))
        self.db.add(SpaceRuleSet(space_id=self.space.id, status="completed", is_active=True, admin_rules={
            "max_capacity": 10, "min_capacity": 1, "operation_hours": "09:00-18:00",
            "food_policy_code": "NO_FOOD_DRINK", "alcohol_policy_code": "NO_ALCOHOL",
        }))
        await self.db.commit()
        self.enterContext(patch.object(events, "get_async_db", self.app_db))
        self.enterContext(patch.object(events.risk_score_calculator, "calculate_risk", return_value={}))
        common = {"space_id": self.space.id, "start_time": "11:00", "end_time": "12:00", "expected_participants": 2}
        for day, route, extra in (
            (17, "/api/events", {"title": "테스트 모임"}),
            (18, "/api/events/space-only", {"purpose": "테스트 예약"}),
        ):
            response = await self.client.post(
                route, headers=self.h(self.proposer_token),
                json={**common, **extra, "activity_date": f"2099-11-{day}"},
            )
            data = response.json()
            self.assertIn("id", data, data)
            self.assertIsNone(data["reservation_contact"])
            owner_response = (await self.client.get(f"/api/events/{data['id']}", headers=self.h(self.token))).json()
            self.assertEqual(owner_response["reservation_contact"]["phone_number"], "01012345678", owner_response)

    async def test_reservation_snapshot_is_visible_only_to_space_owner(self):
        data = {"real_name": "예약 당시 이름", "phone_number": "01012345678", "email": "old@example.invalid"}
        await self.db.execute(update(Event).where(Event.id == self.event_id).values(reservation_contact_snapshot=data))
        await self.db.commit()
        await self.set_contact(self.host)
        for url in (f"/api/events/{self.event_id}", f"/api/deliberations/events/{self.event_id}/light-review/proposal-view"):
            own = (await self.client.get(url, headers=self.h(self.token))).json()
            self.assertEqual(own.get("reservation_contact"), data, own)
            not_owner = (await self.client.get(url, headers=self.h(self.proposer_token))).json()
            self.assertIsNone(not_owner.get("reservation_contact"))

    async def test_early_end_releases_only_remaining_time_and_retries_once(self):
        event_id = self.event.id
        start, scheduled_end = self.event.activity_start_at, self.event.activity_end_at
        self.db.add_all([
            SpaceCalendarEntry(space_id=self.space.id, event_id=event_id, entry_type="BOOKING", start_at=start, end_at=scheduled_end),
            EventParticipant(event_id=event_id, user_id=self.visitor.id, application_status="APPLIED", participant_count=1),
            EventParticipant(event_id=event_id, user_id=self.other.id, application_status="APPLIED", participant_count=1),
            EventAttendanceLog(event_id=event_id, user_id=self.visitor.id, checked_in_at=start, status="CHECKED_IN"),
        ])
        await self.db.commit()
        url = f"/api/events/{event_id}"
        close = url + "/runtime/early-end"
        denied = (await self.client.post(close, headers=self.h(self.token))).json()
        self.assertEqual(denied["code"], "EVENT_EARLY_END_FORBIDDEN")
        requests = await asyncio.gather(*(
            self.client.post(close, headers=self.h(self.proposer_token)) for _ in range(2)
        ))
        results = [result.json() for result in requests]
        self.assertCountEqual([result.get("already_ended") for result in results], [False, True], results)
        self.assertEqual(results[0]["early_ended_at"], results[1]["early_ended_at"])
        ended = datetime.fromisoformat(results[0]["early_ended_at"])
        self.assertEqual((await self.client.get(url, headers=self.h(self.token_for(self.visitor)))).json()["lifecycle_status"], "EVENT_COMPLETED")
        other_headers = self.h(self.token_for(self.other))
        self.assertFalse((await self.client.get(url, headers=other_headers)).json()["review_required"])
        self.assertEqual((await self.client.get(url + "/review/status", headers=other_headers)).json()["next_action"], "NONE")
        self.enterContext(patch.object(events, "get_async_db", self.app_db))
        denied_review = await self.client.post(url + "/review", headers=other_headers, json={"overall_experience_rating": 5, "space_suitability": "good_fit"})
        self.assertEqual(denied_review.json().get("code"), "EVENT_REVIEW_CHECKIN_REQUIRED", denied_review.json())
        self.assertEqual((await self.client.get(url + "/review/status", headers=self.h(self.token_for(self.visitor)))).json()["next_action"], "WRITE_REVIEW")
        async with self.sessions() as db:
            updated = await db.get(Event, event_id)
            self.assertEqual(updated.activity_end_at, scheduled_end)
            self.assertEqual(updated.early_ended_at, ended)
            attendance = (await db.execute(select(EventAttendanceLog).where(EventAttendanceLog.event_id == event_id))).scalar_one()
            self.assertEqual(attendance.checked_out_at, ended)
            self.assertEqual(attendance.status, "CHECKED_OUT")
            blocked = await find_calendar_conflict(db, space_id=self.space.id, start_at=start, end_at=ended)
            self.assertIsNotNone(blocked)
            self.assertIsNone(await find_calendar_conflict(db, space_id=self.space.id, start_at=ended, end_at=scheduled_end))
            notice_rows = (await db.execute(select(PushNotification).where(
                PushNotification.payload["event_id"].astext == str(event_id),
            ))).scalars().all()
            labels = [(row.user_id, row.payload["action_code"]) for row in notice_rows]
            self.assertEqual(labels.count((self.visitor.id, "EVENT_REVIEW_REQUIRED")), 1)
            self.assertEqual(labels.count((self.other.id, "EVENT_ENDED_EARLY")), 1)
            self.assertNotIn((self.other.id, "EVENT_REVIEW_REQUIRED"), labels)
            with patch("app.services.event_lifecycle_service.submit_rule_change_signal_for_event", new_callable=AsyncMock, return_value={}):
                result = await apply_scheduled_event_open_close(db, now_dt=scheduled_end + timedelta(minutes=1))
            self.assertEqual(result["auto_checked_out"], 0)
            self.assertEqual(result["completed"], 0)
