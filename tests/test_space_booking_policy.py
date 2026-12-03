import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

import app.main  # Register ORM relationships before constructing occupancy entries.

from app.services.event_policy_check_service import evaluate_event_policy_checks, with_policy_check_display_details
from app.services.space_calendar_service import CalendarConflict, CalendarConflictError, as_utc_naive, create_event_occupancy, event_booking_windows, has_approved_schedule_exception, schedule_availability_code
from app.routes.spaces import _apply_operation_hours_to_space


def space(*, closed_thursday=False, holiday_closed=False):
    days = [
        {"weekday": weekday, "enabled": not (closed_thursday and weekday == 3), "start_time": "09:00", "end_time": "18:00"}
        for weekday in range(7)
    ]
    return SimpleNamespace(
        timezone="Asia/Seoul",
        opening_hours={"holidays": "휴무" if holiday_closed else "same"},
        weekly_operating_schedule={"period_type": "ALWAYS", "days": days},
        operation_period_type="ALWAYS",
        operation_start_date=None,
        operation_end_date=None,
        min_capacity=2,
        max_capacity=10,
        space_rule_sets=[],
    )


def proposal():
    return SimpleNamespace(
        activity_date="2026-09-30",
        activity_end_date="2026-10-01",
        start_time="16:00",
        end_time="17:00",
        activity_start_at=datetime(2026, 9, 30, 7),
        activity_end_at=datetime(2026, 10, 1, 8),
    )


class SpaceBookingPolicyTests(unittest.IsolatedAsyncioTestCase):
    def test_app_operation_hours_formats_project_to_weekly_schedule(self):
        common = "10:00-22:00"
        grouped = {"weekday": common, "weekend": "10:00-18:00"}
        cases = [
            ({"월": common, "수": common, "금": common}, [0, 2, 4]),
            ({"월": common, "수": common, "공휴일": "휴무"}, [0, 2]),
            (dict.fromkeys("월화수목금토일", common), list(range(7))),
            ({"금": "22:00-02:00"}, [4]),
            ({"토": "10:00-10:00"}, [5]),
            (grouped, list(range(7))),
            ({**grouped, "공휴일": "휴무"}, list(range(7))),
            ({"월": "휴무", **grouped}, list(range(1, 7))),
        ]
        for hours, enabled in cases:
            with self.subTest(hours=hours):
                target = space()
                _apply_operation_hours_to_space(target, {"operation_hours": hours})
                self.assertEqual([day["weekday"] for day in target.weekly_operating_schedule["days"] if day["enabled"]], enabled)
                if "공휴일" in hours:
                    self.assertEqual(target.opening_hours["holidays"], "휴무")
                if "weekend" in hours:
                    self.assertEqual(target.opening_hours["saturday"], "10:00-18:00")

    def test_twenty_four_hour_window_agrees_in_policy_and_calendar(self):
        zone = ZoneInfo("Asia/Seoul")
        target = space()
        _apply_operation_hours_to_space(target, {"operation_hours": {"토": "10:00-10:00"}})
        sunday = datetime(2026, 11, 15)
        for start, end, allowed in [(9, 10, True), (9, 11, False)]:
            payload = {"title": "회의", "activity_date": sunday.date().isoformat(),
                       "start_time": f"{start:02d}:00", "end_time": f"{end:02d}:00", "expected_participants": 2}
            result = evaluate_event_policy_checks(target, payload)
            item = next(x for x in result["items"] if x["sequence"] == 9)
            code = schedule_availability_code(target, as_utc_naive(sunday.replace(hour=start), zone),
                                              as_utc_naive(sunday.replace(hour=end), zone))
            self.assertEqual(code is None, allowed)
            self.assertEqual(item["details"]["time_matched"], allowed)

        _apply_operation_hours_to_space(target, {"operation_hours": {"토": "10:00-10:00", "일": "10:00-10:00"}})
        self.assertIsNone(schedule_availability_code(target, as_utc_naive(sunday.replace(hour=9), zone),
                                                     as_utc_naive(sunday.replace(hour=11), zone)))

    def test_legacy_grouped_hours_and_holiday_apply_without_weekly_schedule(self):
        zone = ZoneInfo("Asia/Seoul")
        target = space()
        target.weekly_operating_schedule = None
        target.opening_hours = {"weekday": "10:00-22:00", "weekend": "10:00-18:00", "공휴일": "휴무"}
        for day, hour, expected in [(datetime(2026, 11, 15), 19, "SPACE_OUTSIDE_OPERATING_HOURS"),
                                    (datetime(2027, 3, 1), 11, "SPACE_CLOSED_HOLIDAY")]:
            start = as_utc_naive(day.replace(hour=hour), zone)
            end = as_utc_naive(day.replace(hour=hour + 1), zone)
            self.assertEqual(schedule_availability_code(target, start, end), expected)

    def test_date_range_reserves_each_days_hours(self):
        windows = event_booking_windows(proposal())
        self.assertEqual(windows, [
            (datetime(2026, 9, 30, 7), datetime(2026, 9, 30, 8)),
            (datetime(2026, 10, 1, 7), datetime(2026, 10, 1, 8)),
        ])
        self.assertTrue(all(schedule_availability_code(space(), *window) is None for window in windows))

    def test_holiday_closure_blocks_hangul_day(self):
        self.assertEqual(
            schedule_availability_code(space(holiday_closed=True), datetime(2026, 10, 9, 7), datetime(2026, 10, 9, 8)),
            "SPACE_CLOSED_HOLIDAY",
        )

    def test_minimum_participants_require_light_adjustment(self):
        payload = {
            "title": "회의", "activity_date": "2026-09-30", "activity_end_date": "2026-10-01",
            "start_time": "16:00", "end_time": "17:00", "expected_participants": 1,
        }
        result = evaluate_event_policy_checks(space(), payload)
        minimum = next(item for item in result["items"] if item["sequence"] == 13)
        self.assertEqual(minimum["status"], "FAIL")
        self.assertEqual(result["review_result"]["status"], "LIGHT_DELIBERATION")

    def test_closed_second_day_requires_general_adjustment(self):
        payload = {
            "title": "회의", "activity_date": "2026-09-30", "activity_end_date": "2026-10-01",
            "start_time": "16:00", "end_time": "17:00", "expected_participants": 2,
        }
        result = evaluate_event_policy_checks(space(closed_thursday=True), payload)
        self.assertEqual(result["review_result"]["status"], "GENERAL_DELIBERATION")


    def test_holiday_requires_general_adjustment_and_explains_exception(self):
        payload = {"title": "회의", "activity_date": "2026-10-09", "start_time": "16:00", "end_time": "17:00", "expected_participants": 2}
        result = evaluate_event_policy_checks(space(holiday_closed=True), payload)
        self.assertEqual(result["review_result"]["status"], "GENERAL_DELIBERATION")
        displayed = with_policy_check_display_details(result)
        item = next(item for item in displayed["items"] if item["sequence"] == 9)
        self.assertEqual(item["details"]["schedule_exception_kind"], "SPACE_CLOSED_HOLIDAY")
        self.assertEqual(item["status"], "FAIL")
        self.assertEqual(item["status_label"], "조정 필요")
        self.assertEqual(item["violation_summary"]["space_rule"]["value"], "공휴일 휴무")
        self.assertIn("명시적 예외 승인", item["violation_summary"]["recommended_action"])
        ordinary = evaluate_event_policy_checks(space(), payload)
        self.assertNotEqual(ordinary["review_result"]["status"], "GENERAL_DELIBERATION")
        wrong_exception = evaluate_event_policy_checks(space(holiday_closed=True), payload, approved_schedule_exception="SPACE_CLOSED_WEEKDAY")
        self.assertEqual(wrong_exception["review_result"]["status"], "GENERAL_DELIBERATION")

    def test_adjustment_labels_do_not_change_warn_classification(self):
        original = {"items": [{"sequence": 1, "status": "WARN", "details": {}}], "review_result": {"status": "AUTO_PASS"}}
        self.assertEqual(with_policy_check_display_details(original)["items"][0]["status_label"], "확인 필요")
        automatic_item = with_policy_check_display_details(original)["items"][0]
        self.assertEqual((automatic_item["status_theme"], automatic_item["status_dot_color"]), ("yellow", "yellow"))
        for status in ("LIGHT_DELIBERATION", "GENERAL_DELIBERATION"):
            result = {**original, "review_result": {"status": status}}
            for locale, label in (("ko", "조정 필요"), ("en", "Adjustment required")):
                item = with_policy_check_display_details(result, locale)["items"][0]
                self.assertEqual(item["status"], "WARN")
                self.assertEqual(item["status_label"], label)
                self.assertEqual(item["violation_summary"]["status_label"], label)
                self.assertEqual((item["status_theme"], item["status_dot_color"]), ("red", "red"))
                self.assertEqual(item["violation_summary"]["status_theme"], "red")
                self.assertEqual(item["violation_summary"]["status_dot_color"], "red")
        self.assertEqual(with_policy_check_display_details(original, adjustment_required=True)["items"][0]["status_label"], "조정 필요")
        self.assertNotIn("status_label", original["items"][0])
        self.assertNotIn("status_theme", original["items"][0])
        failure = {"items": [{"sequence": 4, "status": "FAIL", "details": {}}], "review_result": {"status": "AUTO_PASS"}}
        self.assertEqual(with_policy_check_display_details(failure)["items"][0]["status_theme"], "red")

    async def test_holiday_availability_and_occupied_time_priority(self):
        from app.routes.spaces import get_space_availability
        holiday_space = space(holiday_closed=True)
        db = AsyncMock()
        db.add = Mock()
        db.execute.return_value.scalar_one_or_none = Mock(return_value=holiday_space)
        with patch("app.routes.spaces.find_calendar_conflict", AsyncMock(return_value=None)):
            result = await get_space_availability(1, datetime(2026, 10, 9, 16), datetime(2026, 10, 9, 17), db)
            self.assertFalse(result.available)
            self.assertTrue(result.adjustment_available)
            self.assertEqual(result.adjustment_type, "GENERAL_DELIBERATION")
        with patch("app.routes.spaces.find_calendar_conflict", AsyncMock(return_value=CalendarConflict("SPACE_TIME_OCCUPIED", "Occupied"))):
            result = await get_space_availability(1, datetime(2026, 10, 9, 16), datetime(2026, 10, 9, 17), db)
            self.assertEqual(result.code, "SPACE_TIME_OCCUPIED")
            self.assertFalse(result.adjustment_available)

    async def test_holiday_booking_requires_scoped_general_approval(self):
        self.enterContext(patch('app.services.space_provider_availability_service.assert_new_reservation_allowed',new_callable=AsyncMock))
        from app.routes.deliberations import _approve_schedule_exception_for_event
        holiday_space = space(holiday_closed=True)
        holiday_space.id = 1
        event = proposal()
        event.id, event.space_id, event.proposer_id = 1, 1, 2
        event.activity_date, event.activity_end_date = "2026-10-09", None
        event.activity_start_at, event.activity_end_at = datetime(2026, 10, 9, 7), datetime(2026, 10, 9, 8)
        event.status = "risk_completed"
        event.proposal_check_result = {"items": [{"sequence": 9, "details": {"schedule_exception_kind": "SPACE_CLOSED_HOLIDAY"}}]}
        db = AsyncMock()
        db.add = Mock()
        db.execute.return_value.scalar_one_or_none = Mock(return_value=holiday_space)
        with self.assertRaises(ValueError):
            await create_event_occupancy(db, event=event)
        _approve_schedule_exception_for_event(event, deliberation_id=1, approval_type="LIGHT_DELIBERATION", approved_at=datetime.utcnow())
        self.assertFalse(has_approved_schedule_exception(event, "SPACE_CLOSED_HOLIDAY"))
        _approve_schedule_exception_for_event(event, deliberation_id=1, approval_type="GENERAL_DELIBERATION", approved_at=datetime.utcnow())
        self.assertTrue(has_approved_schedule_exception(event, "SPACE_CLOSED_HOLIDAY"))
        event.activity_end_at = datetime(2026, 10, 9, 9)
        self.assertFalse(has_approved_schedule_exception(event, "SPACE_CLOSED_HOLIDAY"))
        event.activity_end_at = datetime(2026, 10, 9, 8)
        db.execute.side_effect = [Mock(scalar_one_or_none=Mock(return_value=holiday_space)), Mock(scalar_one_or_none=Mock(return_value=None))]
        with patch("app.services.space_calendar_service.find_calendar_conflict", AsyncMock(return_value=None)):
            await create_event_occupancy(db, event=event)
            db.add.assert_called_once()
        db.execute.side_effect = None
        with patch("app.services.space_calendar_service.find_calendar_conflict", AsyncMock(return_value=CalendarConflict("SPACE_TIME_OCCUPIED", "Owner block"))):
            with self.assertRaises(CalendarConflictError):
                await create_event_occupancy(db, event=event)

    async def test_b_consent_keeps_explicit_holiday_exception(self):
        from datetime import timedelta
        from app.routes import deliberations as routes
        from app.schemas.deliberations import GeneralDeliberationConditionConsentRequest
        holiday_space = space(holiday_closed=True)
        holiday_space.id, holiday_space.owner_id = 1, "u_1"
        event = proposal()
        event.id, event.space_id, event.proposer_id = 1, 1, 2
        event.space, event.title, event.expected_participants = holiday_space, "회의", 2
        event.activity_date, event.activity_end_date = "2026-10-09", None
        event.activity_start_at, event.activity_end_at = datetime(2026, 10, 9, 7), datetime(2026, 10, 9, 8)
        event.status = "deliberation_requested"
        event.lifecycle_status = "DELIBERATION_IN_PROGRESS"
        for key in ("categories", "equipment_types", "purpose", "participation_mode", "noise_level", "food_policy", "alcohol_policy", "special_requests", "time_slots"):
            setattr(event, key, None)
        event.proposal_check_result = evaluate_event_policy_checks(holiday_space, routes._general_deliberation_event_payload(event))
        record = SimpleNamespace(id=1, proposer_id=2, event=event, status="PROPOSER_CONDITION_PENDING", approval_context={
            "selected_option": {"option": "B"},
            "provider_decision": {"decision": "CONDITIONAL_PROCEED", "decided_by": 1, "condition_content": "담당자 배치", "condition_scope": "현재 모임", "condition_consent_expires_at": (datetime.utcnow() + timedelta(hours=1)).isoformat()},
        })
        db = AsyncMock()
        db.execute.return_value.scalar_one_or_none = Mock(return_value=record)
        async def session():
            yield db
        with patch.object(routes, "get_async_db", session), patch.object(routes.risk_score_calculator, "calculate_risk", return_value={"risk_class": "LOW", "risk_score": 1}), patch.object(routes, "_apply_selected_general_option_adjustments", return_value=[]), patch.object(routes, "_notify_general_deliberation_final_result", AsyncMock()), patch.object(routes, "_deliberation_to_response", side_effect=lambda obj, **kwargs: obj):
            response = await routes.submit_general_deliberation_condition_consent(1, GeneralDeliberationConditionConsentRequest(consent=True), {"user_id": 2}, db)
        self.assertEqual(response.status, "COMPLETED")
        self.assertTrue(has_approved_schedule_exception(event, "SPACE_CLOSED_HOLIDAY"))
        self.assertEqual(event.proposal_check_status, "AUTO_PASS")
        self.assertEqual(holiday_space.opening_hours["holidays"], "휴무")

if __name__ == "__main__":
    unittest.main()
