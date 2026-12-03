"""Synthetic outbox checks; no database, network, or maintenance loop."""
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import app.main  # noqa: F401 -- register the application ORM models
from sqlalchemy.dialects import postgresql
from app.services import operating_history_service as service


class OperatingSignalContractTests(unittest.IsolatedAsyncioTestCase):
    async def process(self, categories, response=(200, {"success": True}), attempts=0):
        instant = datetime(2026, 10, 21, 8, 42)
        row = SimpleNamespace(payload={"kind": "SIGNAL", "event_id": 1, "revision": 1},
                              status="PENDING", attempts=attempts, last_error=None)
        facts = {"approved": {"approval_type": "AUTO_PASS", "start_at": "2026-10-20T00:00:00Z",
                              "end_at": "2026-10-20T01:00:00Z", "participants": 2},
                 "categories": categories, "outcome": "NORMAL", "actual": {"participants": 2}}
        before = deepcopy(facts)
        case = SimpleNamespace(event_id=1, space_id=2, revision=1, facts=facts)
        db = SimpleNamespace(execute=AsyncMock(side_effect=[Mock(scalar_one_or_none=Mock(return_value=row)),
                                                          Mock(scalar_one_or_none=Mock(return_value=case))]),
                             get=AsyncMock(side_effect=[SimpleNamespace(space_id="synthetic-space", id=2),
                                                        SimpleNamespace(title="synthetic event")]), commit=AsyncMock())
        send = AsyncMock(return_value=response)
        with patch.object(service, "now", return_value=instant), patch("app.services.api_and_d_client.submit_rule_change_signal", send):
            await service.process_outbox(db, limit=1)
        self.assertEqual(facts, before)
        self.assertEqual(row.payload, {"kind": "SIGNAL", "event_id": 1, "revision": 1})
        db.commit.assert_awaited_once()
        return row, send.await_args.args[0], db, instant

    async def test_array_string_and_null_follow_existing_contract(self):
        for value, expected in [(["synthetic-a", "synthetic-b"], "synthetic-a, synthetic-b"),
                                ("synthetic-a", "synthetic-a"), (None, None)]:
            with self.subTest(value=value):
                _, payload, _, _ = await self.process(value)
                self.assertEqual(payload["event_original"]["categories"], expected)
                self.assertEqual(payload["approval_type"], "AUTO_PASS")
                self.assertEqual(payload["event_id"], 1)
                self.assertEqual(payload["space_id"], "synthetic-space")
                self.assertEqual(payload["event_original"]["expected_participants"], 2)
                self.assertEqual(payload["event_reviews"], [])
                self.assertEqual(payload["live_feedback"], [])
                self.assertEqual(payload["approval_context"]["operating_history"]["actual_conditions"], {"participants": 2})

    async def test_422_preserves_failed_job_and_increments_attempt(self):
        row, _, _, instant = await self.process(["synthetic"], (422, {"detail": "synthetic validation failure"}), attempts=2)
        self.assertEqual((row.status, row.last_error, row.attempts), ("FAILED", "AI_OPERATING_SIGNAL_HTTP_422", 3))
        self.assertEqual(row.updated_at, instant)

    async def test_successful_ack_marks_synced(self):
        row, _, _, _ = await self.process(["synthetic"])
        self.assertEqual((row.status, row.last_error, row.attempts), ("SYNCED", None, 1))

    async def test_negative_ack_is_not_success_even_with_http200(self):
        row, _, _, _ = await self.process(["synthetic"], (200, {"success": False}))
        self.assertEqual((row.status, row.last_error), ("FAILED", "AI_OPERATING_SIGNAL_HTTP_200"))

    async def test_selection_retains_first_attempt_or_five_minute_retry_gate(self):
        _, _, db, instant = await self.process(["synthetic"])
        stmt = db.execute.await_args_list[0].args[0].compile(dialect=postgresql.dialect())
        sql = str(stmt)
        self.assertIn("operating_outbox.status !=", sql)
        self.assertIn("operating_outbox.attempts =", sql)
        self.assertIn(" OR operating_outbox.updated_at <=", sql)
        self.assertIn("FOR UPDATE SKIP LOCKED", sql)
        self.assertIn("SYNCED", stmt.params.values())
        self.assertIn(instant - timedelta(minutes=5), stmt.params.values())


from tests import test_operating_history as fixtures
from sqlalchemy import select
from app.models.operating_history import OperatingCase, OperatingOutbox


@unittest.skipUnless(fixtures.URL, "requires disposable operating_history_test database")
class OperatingSignalPostgresTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.OperatingPostgresTests.asyncSetUp
    asyncTearDown = fixtures.OperatingPostgresTests.asyncTearDown
    event = fixtures.OperatingPostgresTests.event
    request = fixtures.OperatingPostgresTests.request

    async def test_signal_payload_and_retry_boundary_on_postgres(self):
        event, checkout, _ = await self.event()
        await service.save_case(self.db, event, self.space, self.owner.id, self.request(event, checkout))
        row = (await self.db.execute(select(OperatingOutbox).where(OperatingOutbox.payload["kind"].astext == "SIGNAL"))).scalar_one()
        case = (await self.db.execute(select(OperatingCase))).scalar_one()
        original = deepcopy(case.facts)
        instant = service.now()
        send = AsyncMock(return_value=(422, {"detail": "synthetic rejection"}))
        with patch("app.services.api_and_d_client.submit_rule_change_signal", send), patch.object(service, "now", return_value=instant):
            await service.process_outbox(self.db)
        self.assertEqual((row.status, row.attempts), ("FAILED", 1))
        instant = row.updated_at  # BaseModel records the actual persisted retry clock.
        self.assertEqual(send.await_args.args[0]["event_original"]["categories"], "교육, 워크숍")
        with patch("app.services.api_and_d_client.submit_rule_change_signal", send), patch.object(service, "now", return_value=instant + timedelta(minutes=5) - timedelta(microseconds=1)):
            await service.process_outbox(self.db)
        self.assertEqual(send.await_count, 1)
        send.return_value = (200, {"success": True})
        with patch("app.services.api_and_d_client.submit_rule_change_signal", send), patch.object(service, "now", return_value=instant + timedelta(minutes=5)):
            await service.process_outbox(self.db)
            await service.process_outbox(self.db)
        self.assertEqual((row.status, row.last_error, row.attempts), ("SYNCED", None, 2))
        self.assertEqual(send.await_count, 2)
        await self.db.refresh(case)
        self.assertEqual(case.facts, original)
        self.assertIsInstance(case.facts["categories"], list)
