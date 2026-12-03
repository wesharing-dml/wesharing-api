import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import fcm_service
from app.services.push_notification_service import push_click_landing


class PushLandingContractTests(unittest.TestCase):
    def test_inbox_landing_survives_fcm_string_serialization(self):
        data = {
            **push_click_landing(),
            "notification_id": 123,
            "action_code": "PEER_SUPPORT_REQUEST",
            "target_endpoint": "/api/deliberations/events/1556",
            "target_params": {"event_id": 1556},
        }
        with (
            patch.object(fcm_service, "initialize_fcm", return_value=True),
            patch.object(fcm_service.messaging, "send_each_for_multicast", return_value=SimpleNamespace(success_count=1, failure_count=0)) as send,
        ):
            result = fcm_service.send_multicast_notification(tokens=["fake-test-token"], title="test", body="test", data=data)
        self.assertTrue(result["success"])
        message = send.call_args.args[0]
        self.assertEqual(message.data["push_click_action"], "OPEN_NOTIFICATIONS")
        self.assertEqual(message.data["landing_screen"], "notifications")
        self.assertEqual(message.data["landing_endpoint"], "/api/notifications/me")
        self.assertTrue(message.data["landing_deep_link"].endswith("://notifications"))
        self.assertEqual(message.data["target_endpoint"], data["target_endpoint"])
        self.assertEqual(message.data["action_code"], data["action_code"])
        self.assertEqual(message.data["notification_id"], "123")
