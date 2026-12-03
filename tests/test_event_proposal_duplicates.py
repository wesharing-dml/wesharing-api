"""Duplicate submission must not reopen cancelled or confirmed bookings."""
import sqlite3
import importlib.util
from contextlib import nullcontext
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import app.main
from fastapi import HTTPException
from sqlalchemy.dialects import sqlite
from app.routes import events
from app.models.events import Event
from app.schemas.events import EventProposalRequest
from app.services.space_calendar_service import CalendarConflict


class DuplicateProposalTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_unfinished_submissions_are_reused(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.executescript("""
            CREATE TABLE events(id INTEGER, space_id INTEGER, proposer_id INTEGER, title TEXT,
                created_at TEXT, deleted_at TEXT, lifecycle_status TEXT, status TEXT,
                activity_start_at TEXT, activity_end_at TEXT);
            CREATE TABLE event_payments(event_id INTEGER, status TEXT, deleted_at TEXT);
        """)
        start = datetime(2030, 1, 1, 5)
        submitted = Event(space_id=628, proposer_id=1, title="Workshop", activity_start_at=start,
                          activity_end_at=start + timedelta(hours=1))
        candidates = {}
        async def execute(query):
            sql = str(query.with_only_columns(Event.id).compile(
                dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}))
            rows = [candidates[row[0]] for row in conn.execute(sql)]
            return Mock(scalars=Mock(return_value=Mock(unique=Mock(return_value=Mock(all=Mock(return_value=rows))))))
        session = SimpleNamespace(execute=execute)
        cases = [("PAYMENT_PENDING", "risk_completed", False, True),
                 ("PAYMENT_IN_PROGRESS", "risk_completed", False, True),
                 (None, "risk_completed", False, True),
                 ("CANCELLED", "risk_completed", False, False),
                 ("PAYMENT_PENDING", "cancelled", False, False),
                 ("REJECTED", "rejected", False, False),
                 ("EXPIRED_UNPAID", "risk_completed", False, False),
                 ("PAYMENT_COMPLETED", "risk_completed", False, False),
                 ("EVENT_IN_PROGRESS", "risk_completed", False, False),
                 ("EVENT_COMPLETED", "risk_completed", False, False),
                 ("PAYMENT_PENDING", "risk_completed", True, False)]
        for lifecycle, status, completed_payment, reusable in cases:
            with self.subTest(lifecycle=lifecycle, status=status, paid=completed_payment):
                conn.execute("DELETE FROM events")
                conn.execute("DELETE FROM event_payments")
                now = datetime.utcnow()
                conn.execute("INSERT INTO events VALUES(1,628,1,'Workshop',?,NULL,?,?,?,?)",
                    (now.isoformat(' '), lifecycle, status, start.strftime('%Y-%m-%d %H:%M:%S.%f'),
                     submitted.activity_end_at.strftime('%Y-%m-%d %H:%M:%S.%f')))
                if completed_payment:
                    conn.execute("INSERT INTO event_payments VALUES(1,'COMPLETED',NULL)")
                candidate = SimpleNamespace(id=1, lifecycle_status=lifecycle, created_at=now)
                candidates[1] = candidate
                found = await events._find_recent_duplicate_event(session, submitted)
                self.assertIs(found, candidate if reusable else None)

    async def test_occupancy_is_checked_before_returning_a_pending_duplicate(self):
        session = AsyncMock()
        session.execute.return_value = Mock(scalar_one_or_none=Mock(return_value=SimpleNamespace(id=628, timezone="Asia/Seoul",owner_id="u_2")))
        async def db():
            yield session
        request = EventProposalRequest(space_id=628, title="Workshop", activity_date="2030-01-01",
            start_time="14:00", end_time="15:00", expected_participants=2)
        pending = SimpleNamespace(id=1589)
        has_provider = importlib.util.find_spec("app.services.provider_management_service") is not None
        with (patch.object(events, "get_async_db", db),
              patch.object(events,"policy_lock",AsyncMock()),
              patch.object(events, "assert_new_reservation_allowed", AsyncMock()),
              patch.object(events,"assert_no_sanction",AsyncMock()),
              patch.object(events,"assert_counterparties_allowed",AsyncMock()),
              patch.object(events,"assert_relation_allowed",AsyncMock()),
              patch.object(events, "_find_recent_duplicate_event", AsyncMock(return_value=pending)),
              patch("app.services.provider_management_service.pricing_snapshot", return_value={}) if has_provider else nullcontext(),
              patch("app.services.provider_management_service.assert_paid_reservation_allowed", AsyncMock()) if has_provider else nullcontext(),
              patch.object(events, "event_schedule_availability_code", return_value=None),
              patch.object(events, "find_calendar_conflict", AsyncMock()) as conflict,
              patch.object(events, "_event_to_response", return_value="pending-response") as response):
            for duplicate in (None, pending):
                with patch.object(events, "_find_recent_duplicate_event", AsyncMock(return_value=duplicate)):
                    conflict.return_value = CalendarConflict("SPACE_TIME_OCCUPIED", "Occupied")
                    with self.assertRaises(HTTPException) as error:
                        await events.propose_event(request, locale="ko", accept_language=None, user_data={"user_id":1})
                    self.assertEqual(error.exception.detail["code"], "SPACE_TIME_OCCUPIED")
                    response.assert_not_called()
                    session.commit.assert_not_awaited()
            conflict.return_value = None
            result = await events.propose_event(request, locale="ko", accept_language=None, user_data={"user_id":1})
            self.assertEqual(result, "pending-response")
            self.assertEqual(conflict.call_args.kwargs["exclude_event_id"], 1589)
            session.commit.assert_not_awaited()
