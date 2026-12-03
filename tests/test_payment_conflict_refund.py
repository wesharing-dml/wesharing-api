import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.routes.payments import _refund_after_payment_conflict, _space_conflict_refund_key


class PaymentConflictRefundTests(unittest.IsolatedAsyncioTestCase):
    async def test_refund_uses_stable_uuid_and_saves_response(self):
        original_payload = {"provider": "o2plus"}
        payment = SimpleNamespace(
            id=764,
            payment_reference="EVP-1160-109",
            final_amount=39900,
            external_payment_payload=original_payload,
            status="PAYMENT_CREATED",
            current_step="external_payment",
        )
        event = SimpleNamespace(id=1160, lifecycle_status="PAYMENT_IN_PROGRESS", status="risk_completed")
        db = SimpleNamespace()

        with (
            patch("app.routes.payments.cancel_external_payment", new_callable=AsyncMock) as cancel,
            patch("app.routes.payments.release_event_occupancy", new_callable=AsyncMock) as release,
        ):
            cancel.return_value = (200, {"status": "CANCELLED"}, {"order_id": payment.payment_reference})

            self.assertTrue(await _refund_after_payment_conflict(db, payment=payment, event=event, reason="test"))

            key = cancel.call_args.kwargs["idempotency_key"]
            self.assertEqual(uuid.UUID(key).version, 4)
            self.assertEqual(key, _space_conflict_refund_key(payment.payment_reference))
            self.assertNotEqual(key, _space_conflict_refund_key("EVP-1160-110"))
            self.assertEqual(payment.status, "CANCELLED")
            self.assertEqual(payment.external_payment_payload["automatic_space_conflict_refund"]["response_status"], 200)
            self.assertNotIn("automatic_space_conflict_refund", original_payload)
            release.assert_awaited_once_with(db, event.id)


if __name__ == "__main__":
    unittest.main()
