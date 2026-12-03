import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi import BackgroundTasks, HTTPException
import app.main  # noqa: F401 - register ORM relationships
from app.routes import payments
from app.schemas.event_payments import EventPaymentCancelRequest
from app.services import event_lifecycle_service as lifecycle


class CancellationTransactionTests(unittest.IsolatedAsyncioTestCase):
    async def test_payment_cancel_serializes_and_does_not_repeat_event_notice(self):
        for already_cancelled in (False, True):
            with self.subTest(already_cancelled=already_cancelled):
                event = SimpleNamespace(id=1, lifecycle_status="CANCELLED" if already_cancelled else "PAYMENT_COMPLETED",
                                        status="cancelled" if already_cancelled else "approved")
                payment = SimpleNamespace(id=7, status="COMPLETED", final_amount=100,
                    payment_reference="fixture", external_payment_payload={}, external_payment_code="fixture")
                db = AsyncMock()
                order = []

                async def locked(*args):
                    order.append("lock")

                async def context(*args):
                    order.append("context")
                    return payment, event, None, None, None

                with (
                    patch.object(payments, "policy_lock", AsyncMock(side_effect=locked)) as lock,
                    patch.object(payments, "get_payment_context_by_payment_id", AsyncMock(side_effect=context)),
                    patch.object(payments, "_calculate_cancel_policy", return_value={"refund_amount": 0,
                        "cancel_fee_amount": 100, "refund_policy_code": "fixture", "refund_policy_label": "fixture", "event_start_at": None}),
                    patch.object(payments, "_is_web_demo_bypass_payment", return_value=True),
                    patch.object(payments, "cancel_external_payment", AsyncMock()) as external,
                    patch.object(payments, "release_event_occupancy", AsyncMock()) as release,
                    patch.object(payments, "cancel_scheduled_event_entry_notices", AsyncMock()),
                    patch("app.services.event_cancellation_notice_service.notify_cancellation", AsyncMock()) as notice,
                ):
                    request = EventPaymentCancelRequest(cancel_reason="fixture cancellation")
                    await payments.cancel_payment(7, request, BackgroundTasks(), {"user_id": 2}, db)
                    self.assertEqual(order, ["lock", "context"])
                    self.assertEqual(notice.await_count, 0 if already_cancelled else 1)
                    release.assert_awaited_once_with(db, 1)
                    with self.assertRaises(HTTPException) as caught:
                        await payments.cancel_payment(7, request, BackgroundTasks(), {"user_id": 2}, db)
                    self.assertEqual(caught.exception.status_code, 409)
                    self.assertEqual(lock.await_count, 2)
                    self.assertEqual(notice.await_count, 0 if already_cancelled else 1)
                    external.assert_not_awaited()

    async def test_auto_expiry_refreshes_after_lock_and_preserves_manual_cancellation(self):
        now = datetime.utcnow()
        event = SimpleNamespace(id=1, lifecycle_status="PAYMENT_PENDING", early_ended_at=None, deleted_at=None)
        db = AsyncMock()
        db.execute.return_value = Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=[event]))))

        async def concurrent_cancellation(*args):
            event.lifecycle_status = "CANCELLED"

        db.refresh.side_effect = concurrent_cancellation
        with (
            patch.object(lifecycle, "_parse_event_datetime_window", return_value=(now-timedelta(hours=2), now-timedelta(hours=1))),
            patch.object(lifecycle, "_expire_general_deliberation_condition_consents", AsyncMock(return_value=0)),
            patch.object(lifecycle, "policy_lock", AsyncMock()) as lock,
            patch("app.services.event_cancellation_notice_service.notify_cancellation", AsyncMock()) as notice,
        ):
            await lifecycle.apply_scheduled_event_open_close(db, now_dt=now)
        lock.assert_awaited_once_with(db)
        db.refresh.assert_awaited_once_with(event)
        self.assertEqual(event.lifecycle_status, "CANCELLED")
        notice.assert_not_awaited()
