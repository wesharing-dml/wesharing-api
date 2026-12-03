import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from app.services.event_cancellation_notice_service import notify_cancellation


class CancellationRecipientTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_approved_people_and_proposer_excluding_actor(self):
        db=AsyncMock()
        owner=Mock();owner.scalar_one_or_none.return_value=82
        people=Mock();people.scalars.return_value.all.return_value=[19,80]
        db.execute.side_effect=[owner,people]
        event=SimpleNamespace(id=1,space_id=3,proposer_id=19,title="테스트 모임",activity_date="2026-11-30",start_time="09:00",end_time="10:00",lifecycle_status="CANCELLED")
        with patch('app.services.event_cancellation_notice_service.enqueue_push_notification',new=AsyncMock()) as send:
            await notify_cancellation(db,event,actor_user_id=19,reason="일정 변경")
            self.assertEqual([call.kwargs['user_id'] for call in send.call_args_list],[80,82])
            self.assertIn("application_status='APPROVED'",str(db.execute.call_args_list[1].args[0]))
            self.assertIn("일정 변경", send.call_args.kwargs["body_i18n"]["ko"])
            self.assertIn("테스트 모임", send.call_args.kwargs["body_i18n"]["en"])

    async def test_unpaid_automatic_cancellation_only_notifies_proposer(self):
        db=AsyncMock()
        event=SimpleNamespace(id=1,space_id=3,proposer_id=19,title="테스트 모임",activity_date="2026-11-30",start_time="09:00",end_time="10:00",lifecycle_status="EXPIRED_UNPAID")
        with patch('app.services.event_cancellation_notice_service.enqueue_push_notification',new=AsyncMock()) as send:
            await notify_cancellation(db,event,automatic=True,reason="결제 기한 만료")
            self.assertEqual(send.call_args.kwargs['user_id'],19)
            db.execute.assert_not_awaited()

    async def test_failed_cancel_push_retries_once_then_records_failure(self):
        from app.services import push_notification_service as push
        event=SimpleNamespace(id=9,user_id=19,title="취소",body="사유",notification_type="EVENT_STATUS_CHANGED",
            action_code="EVENT_CANCELLED",target_endpoint="/api/events/me",target_method="GET",target_params={},payload={},send_attempt_count=0)
        db=AsyncMock()
        def notification_result():return Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=[event]))))
        def token_result():return Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=[]))))
        db.execute.side_effect=[notification_result(),token_result(),notification_result(),token_result()]
        with patch.object(push.fcm_service,'send_multicast_notification',return_value={'success':False,'reason':'NO_TOKENS'}):
            await push.dispatch_pending_push_notifications(db)
            self.assertEqual(event.delivery_status,'QUEUED')
            self.assertIsNotNone(event.scheduled_at)
            self.assertAlmostEqual((event.scheduled_at-datetime.utcnow()).total_seconds(), 60, delta=2)
            await push.dispatch_pending_push_notifications(db)
            self.assertEqual(event.delivery_status,'FAILED')
            self.assertEqual(event.send_attempt_count,2)
