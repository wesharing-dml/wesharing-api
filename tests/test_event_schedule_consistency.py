"""Reservation dates used for display must agree with occupancy checks."""

import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import app.main
from fastapi import HTTPException
from starlette.requests import Request

from app.routes import events
from app.schemas.events import EventProposalPatchRequest, EventProposalRequest, SpaceOnlyReservationRequest
from app.services.space_calendar_service import CalendarConflict, event_booking_windows


class EventScheduleConsistencyTests(unittest.IsolatedAsyncioTestCase):
    def proposal(self, **fields):
        return EventProposalRequest(**{
            "space_id": 1, "title": "fixture", "expected_participants": 2,
            "activity_date": "2099-11-17", "start_time": "11:00", "end_time": "12:00", **fields,
        })

    def event(self, request):
        return SimpleNamespace(**{key: getattr(request, key) for key in
            ("activity_date", "activity_end_date", "start_time", "end_time")},
            activity_start_at=None, activity_end_at=None)

    async def test_previous_day_and_same_day_time_mismatch(self):
        for fields in (
            {"activity_start_at": "2099-11-16T02:00:00Z", "activity_end_at": "2099-11-16T03:00:00Z"},
            {"activity_start_at": "2099-11-17T01:00:00Z", "activity_end_at": "2099-11-17T03:00:00Z"},
            {"activity_end_at": "2099-11-18T03:00:00Z"},
        ):
            with self.subTest(fields=fields):
                request = self.proposal(**fields)
                event = self.event(request)
                with self.assertRaises(HTTPException) as error:
                    events._apply_event_request_utc_window(event, request)
                self.assertEqual(error.exception.detail["code"], "EVENT_SCHEDULE_MISMATCH")
                self.assertIsNone(event.activity_start_at)
                scope = {"type": "http", "path": "/api/events/space-only", "headers": [], "route": object()}
                response = await app.main.http_exception_handler(Request(scope), error.exception)
                self.assertEqual(response.status_code, 200)

    def test_utc_conversion_matches_local_date_across_midnight(self):
        request = self.proposal(start_time="01:00", end_time="02:00",
            activity_start_at="2099-11-16T16:00:00Z", activity_end_at="2099-11-16T17:00:00Z")
        event = self.event(request)
        events._apply_event_request_utc_window(event, request)
        self.assertEqual(event_booking_windows(event), [(datetime(2099, 11, 16, 16), datetime(2099, 11, 16, 17))])

    def test_overnight_and_multi_day_windows(self):
        for last_day in (None, "2099-11-18"):
            for end in ("02:00", "22:00"):
                with self.subTest(last_day=last_day, end=end):
                    request = self.proposal(start_time="22:00", end_time=end, activity_end_date=last_day)
                    event = self.event(request)
                    events._apply_event_request_utc_window(event, request)
                    windows = event_booking_windows(event)
                    self.assertEqual(len(windows), 1 if last_day is None else 2)
                    self.assertEqual(windows[0][0], event.activity_start_at)
                    self.assertEqual(windows[-1][1], event.activity_end_at)
                    self.assertGreater(windows[0][1], windows[0][0])

    def test_partial_edit_and_non_schedule_edits(self):
        request = self.proposal(activity_end_date="2099-11-18")
        event = self.event(request)
        events._apply_event_request_utc_window(event, request)
        previous = (event.activity_start_at, event.activity_end_at)
        events._apply_patch_to_event(event, EventProposalPatchRequest(title="updated"))
        self.assertEqual((event.activity_start_at, event.activity_end_at), previous)
        events._apply_patch_to_event(event, EventProposalPatchRequest(activity_end_date=None,
            activity_start_at="2099-11-17T02:00:00Z"))
        self.assertIsNone(event.activity_end_date)
        self.assertEqual(event.activity_end_at, datetime(2099, 11, 17, 3))
        with self.assertRaises(HTTPException) as error:
            events._apply_patch_to_event(event, EventProposalPatchRequest(activity_start_at="2099-11-16T02:00:00Z"))
        self.assertEqual(error.exception.detail["code"], "EVENT_SCHEDULE_MISMATCH")

    async def test_space_only_mismatch_is_rejected_and_correct_dates_hit_owner_block(self):
        db = AsyncMock()
        db.add = Mock()
        space = SimpleNamespace(id=1, owner_id="u_2", timezone="Asia/Seoul")
        db.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=space))

        async def session():
            yield db

        with (
            patch.object(events, "get_async_db", session),
            patch.object(events, "policy_lock", AsyncMock()),
            patch.object(events, "assert_new_reservation_allowed", AsyncMock(), create=True),
            patch.object(events, "assert_no_sanction", AsyncMock()),
            patch.object(events, "assert_counterparties_allowed", AsyncMock()),
            patch.object(events, "assert_relation_allowed", AsyncMock()),
            patch("app.services.provider_management_service.pricing_snapshot", return_value={}),
            patch("app.services.provider_management_service.assert_paid_reservation_allowed", AsyncMock()),
            patch.object(events, "_find_recent_duplicate_event", AsyncMock(return_value=None)),
            patch.object(events, "event_schedule_availability_code", return_value=None),
            patch.object(events, "find_calendar_conflict", AsyncMock(
                return_value=CalendarConflict("SPACE_TIME_OCCUPIED", "Owner block"),
            )) as conflict,
        ):
            for timestamp, code in (("2099-11-16T02:00:00Z", "EVENT_SCHEDULE_MISMATCH"),
                                    ("2099-11-17T02:00:00Z", "SPACE_TIME_OCCUPIED")):
                request = SpaceOnlyReservationRequest(space_id=1, purpose="fixture", expected_participants=2,
                    activity_date="2099-11-17", start_time="11:00", end_time="12:00", activity_start_at=timestamp)
                with self.assertRaises(HTTPException) as error:
                    await events.propose_space_only_reservation(request, "ko", None, {"user_id": 1}, db)
                self.assertEqual(error.exception.detail["code"], code)
            conflict.assert_awaited_once()
            self.assertEqual(conflict.call_args.kwargs["start_at"], datetime(2099, 11, 17, 2))
            self.assertEqual(conflict.call_args.kwargs["end_at"], datetime(2099, 11, 17, 3))
            db.add.assert_not_called()
            db.commit.assert_not_awaited()
