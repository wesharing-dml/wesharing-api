import json
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import app.main  # noqa: F401 - initialize model relationships
from app.models.push_notifications import PushNotification
from app.routes.notifications import _notification_response
from app.services import fcm_service
from app.services.push_notification_service import (
    dispatch_pending_push_notifications,
    enqueue_push_notification,
)


CASES = (
    (
        "RULE_CHANGE_PROPOSAL_CREATED",
        "공간 규칙 변경 제안",
        "운영 사례에 따른 변경 근거를 확인해주세요.",
        "Space rule change proposal",
        "Please review the operating evidence supporting the proposed changes.",
        "/api/spaces/1/rule-change/proposals/operating-example",
    ),
    (
        "SPACE_RULE_UPDATED",
        "공간 규칙 변경 완료",
        "선택한 항목의 실제 적용 내용을 확인해주세요.",
        "Space rules updated",
        "Please review the changes applied to the selected items.",
        "/api/spaces/1/rule-change/logs/1",
    ),
)


class RuleChangeNotificationI18nTests(unittest.IsolatedAsyncioTestCase):
    async def test_enqueue_inbox_and_fcm_keep_both_translations_and_routing(self):
        for action, ko_title, ko_body, en_title, en_body, endpoint in CASES:
            with self.subTest(action=action):
                db = AsyncMock()
                db.add = Mock()
                notification = await enqueue_push_notification(
                    db, user_id=1, notification_type=action, category="rule_change",
                    action_code=action, title=ko_title, body=ko_body,
                    target_endpoint=endpoint, target_params={"space_id": 1},
                )
                notification.id = 1
                notification.is_read = False
                notification.created_at = datetime(2026, 10, 21)
                notification.send_attempt_count = 0
                titles = {"ko": ko_title, "en": en_title}
                bodies = {"ko": ko_body, "en": en_body}
                for locale, language in ((None, "ko"), ("ko", "ko"), ("en", "en"), ("en-US", "en")):
                    view = _notification_response(notification, locale=locale)
                    self.assertEqual((view.title, view.body), (titles[language], bodies[language]))
                    self.assertEqual(view.title_i18n, titles)
                    self.assertEqual(view.body_i18n, bodies)
                    self.assertEqual(view.action_code, action)
                    self.assertEqual(view.target_endpoint, endpoint)
                    self.assertEqual(view.push_click_action, "OPEN_NOTIFICATIONS")
                db.execute.side_effect = [
                    Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=[notification])))),
                    Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=[SimpleNamespace(fcm_token="synthetic-token")])))),
                ]
                with patch.object(fcm_service, "initialize_fcm", return_value=True), patch.object(
                    fcm_service.messaging, "send_each_for_multicast",
                    return_value=SimpleNamespace(success_count=1, failure_count=0),
                ) as send:
                    self.assertEqual(await dispatch_pending_push_notifications(db), 1)
                data = send.call_args.args[0].data
                self.assertEqual(json.loads(data["title_i18n"]), titles)
                self.assertEqual(json.loads(data["body_i18n"]), bodies)
                self.assertEqual(data["action_code"], action)
                self.assertEqual(data["target_endpoint"], endpoint)
                self.assertEqual(data["push_click_action"], "OPEN_NOTIFICATIONS")

    async def test_existing_notifications_without_i18n_are_translated_on_read(self):
        for action, ko_title, ko_body, en_title, en_body, endpoint in CASES:
            with self.subTest(action=action):
                notification = PushNotification(
                    id=1, user_id=1, notification_type=action, category="rule_change",
                    title=ko_title, body=ko_body, target_endpoint=endpoint,
                    target_method="GET", payload={"action_code": action},
                    delivery_status="SENT", is_read=False,
                )
                view = _notification_response(notification, locale="en")
                self.assertEqual((view.title, view.body), (en_title, en_body))
                self.assertNotIn("title_i18n", notification.payload)
                self.assertEqual((notification.title, notification.body), (ko_title, ko_body))
