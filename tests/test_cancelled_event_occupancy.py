import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi import BackgroundTasks, HTTPException
import app.main
from app.routes import events, spaces
from app.schemas.events import EventCancelRequest
from app.services import space_calendar_service as calendar

START, END = datetime(2026, 10, 10, 5), datetime(2026, 10, 10, 8)


def booking(*, cancelled=True, kind="BOOKING"):
    event = SimpleNamespace(
        deleted_at=None, lifecycle_status="CANCELLED" if cancelled else "PAYMENT_COMPLETED",
        status="cancelled" if cancelled else "payment_completed",
        activity_start_at=START, activity_end_at=END, activity_date="2026-10-10",
        activity_end_date=None, start_time="14:00", end_time="17:00", time_slots=None,
    )
    return SimpleNamespace(id=430, event_id=671, entry_type=kind, event=event, is_active=True,
        start_at=START, end_at=END, reference_code="EVENT-671", reason=None)


def result(rows):
    return Mock(scalars=Mock(return_value=rows))


class CancellationOccupancyTests(unittest.IsolatedAsyncioTestCase):
    async def test_stale_cancelled_booking_does_not_block_rebooking(self):
        entry = booking()
        db = SimpleNamespace(execute=AsyncMock(side_effect=[result([entry]), result([])]))
        self.assertIsNone(await calendar.find_calendar_conflict(db, space_id=338, start_at=START, end_at=END))
        self.assertFalse(spaces._calendar_entry_response(entry).is_active)
        self.assertTrue(entry.is_active)  # Read APIs do not rewrite stored records.

    async def test_live_booking_and_owner_blocks_remain_blockers(self):
        for entry in (booking(cancelled=False), booking(kind="OWNER_BLOCK"), booking(kind="HOLIDAY")):
            with self.subTest(kind=entry.entry_type):
                db = SimpleNamespace(execute=AsyncMock(return_value=result([entry])))
                conflict = await calendar.find_calendar_conflict(db, space_id=338, start_at=START, end_at=END)
                self.assertIsNotNone(conflict)
                self.assertEqual(conflict.code, "SPACE_TIME_OCCUPIED")
                self.assertTrue(spaces._calendar_entry_response(entry).is_active)

    async def test_release_changes_only_booking_entries(self):
        db = AsyncMock()
        await calendar.release_event_occupancy(db, 671)
        from sqlalchemy.dialects import postgresql
        query = db.execute.call_args.args[0].compile(dialect=postgresql.dialect())
        self.assertIn("entry_type", str(query))
        self.assertIn("BOOKING", query.params.values())
        self.assertIn(671, query.params.values())

    async def test_cancel_and_retry_release_before_commit_without_duplicate_notices(self):
        event = SimpleNamespace(id=671, proposer_id=696, lifecycle_status="PAYMENT_COMPLETED",
            status="payment_completed", title="Workshop", participants=[], updated_at=START)
        db = AsyncMock()
        db.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=event))
        order = []

        async def released(*args):
            order.append("release")

        async def committed():
            order.append("commit")

        db.commit.side_effect = committed
        with (
            patch.object(events, "release_event_occupancy", AsyncMock(side_effect=released)) as release,
            patch("app.services.event_cancellation_notice_service.notify_cancellation", new=AsyncMock()) as notify,
            patch.object(events, "cancel_scheduled_event_entry_notices", AsyncMock()),
        ):
            first = await events.cancel_event(671, EventCancelRequest(), BackgroundTasks(), {"user_id": 696}, db)
            retry = await events.cancel_event(671, EventCancelRequest(), BackgroundTasks(), {"user_id": 696}, db)
            self.assertEqual((first.lifecycle_status, retry.lifecycle_status), ("CANCELLED", "CANCELLED"))
            self.assertEqual(order, ["release", "commit", "release", "commit"])
            self.assertEqual(release.await_count, 2)
            self.assertEqual(notify.await_count, 1)

    async def test_unauthorized_cancel_cannot_release_booking(self):
        event = SimpleNamespace(id=671, proposer_id=696, lifecycle_status="CANCELLED", status="cancelled")
        db = AsyncMock()
        db.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=event))
        with patch.object(events, "release_event_occupancy", AsyncMock()) as release:
            with self.assertRaises(HTTPException) as error:
                await events.cancel_event(671, EventCancelRequest(), BackgroundTasks(), {"user_id": 999}, db)
            self.assertEqual(error.exception.status_code, 403)
            release.assert_not_awaited()
            db.commit.assert_not_awaited()
