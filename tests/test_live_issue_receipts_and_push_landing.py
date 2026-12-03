import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import app.main
from app.routes import trust
from app.routes.notifications import _notification_response
from app.models.push_notifications import PushNotification
from app.services.push_notification_service import dispatch_pending_push_notifications
from app.services.proof_package_pdf_service import build_issue_receipt_preview_rows, generate_issue_receipt_pdf
from app.services.rule_change_apind_service import _enqueue_rule_change_proposal_notification


class LiveIssueReceiptsAndPushTests(unittest.IsolatedAsyncioTestCase):
    async def test_issue_preview_and_pdf_contain_request_action_and_evaluation(self):
        now = datetime(2026, 10, 6)
        issue = SimpleNamespace(id=1, reporter_user_id=3, category='TEMPERATURE', title='온도를 낮춰 주세요',
            description='에어컨 온도를 24도로 낮춰주세요', reported_at=now, resolved_at=now, status='RESOLVED',
            metadata_json={'handled_by_user_id': 2, 'action_note': '24도로 조정했습니다', 'resolution_result': 'FULLY_RESOLVED', 'handled_at': now.isoformat(),
                'evaluations': {'3': {'result': 'SATISFIED', 'comment': '감사합니다'}}})
        event = SimpleNamespace(id=1, title='테스트 모임', activity_date='2026-10-06')
        space = SimpleNamespace(name='테스트 공간')
        reporter, handler = SimpleNamespace(nickname='요청자'), SimpleNamespace(nickname='조치 담당자')
        db = AsyncMock()
        db.execute.return_value.one_or_none = Mock(return_value=(issue, event, space, reporter))
        db.get.return_value = handler
        preview = await trust.get_trust_receipt_preview('issue-1:EVENT_ISSUE_RECEIPT', 'ko', {'user_id': 3}, db)
        rows = {r.label:r.value for r in preview.rows}
        self.assertEqual(rows['요청 유형'], '온도')
        self.assertEqual(rows['조치 내용'], '24도로 조정했습니다')
        self.assertEqual(rows['요청자 평가'], '만족')
        self.assertEqual(rows['조치 담당자'], '조치 담당자')
        self.assertTrue(generate_issue_receipt_pdf(list(rows.items()), title=event.title).startswith(b'%PDF'))
        self.assertTrue(generate_issue_receipt_pdf([('요청 내용', '<img src="/nonexistent/untrusted-input.png"/>')], title=event.title).startswith(b'%PDF'))
        with patch.object(trust, 'S3FileUtil') as s3:
            s3.return_value.generate_download_presigned_url.return_value='https://example.invalid/proof.pdf'
            response=await trust.get_trust_receipt_download_url('issue-1:EVENT_ISSUE_RECEIPT', 'ko', {'user_id':3}, db)
            self.assertTrue(response.can_download)
            s3.return_value.upload_file_bytes.assert_called_once()
        db.execute.return_value.one_or_none = Mock(return_value=None)
        with self.assertRaises(Exception) as error:
            await trust.get_trust_receipt_preview('issue-1:EVENT_ISSUE_RECEIPT','ko',{'user_id':99},db)
        self.assertEqual(error.exception.status_code,404)

    async def test_push_inbox_landing_preserves_notification_card_target(self):
        notification=PushNotification(id=1,user_id=3,notification_type='EVENT_ISSUE_UPDATED',category='issue_rule_adjustment',
            title='조치 완료',body='확인해 주세요',target_endpoint='/api/events/1/runtime/issues/1',target_method='GET',target_params={'event_id':1,'issue_id':1},
            payload={'action_code':'ISSUE_RESOLVED'},delivery_status='QUEUED',send_attempt_count=0,is_read=False,created_at=datetime(2026,10,6))
        response=_notification_response(notification,locale='ko')
        self.assertEqual(response.push_click_action,'OPEN_NOTIFICATIONS')
        self.assertEqual(response.landing_endpoint,'/api/notifications/me')
        self.assertTrue(any(route.path == response.landing_endpoint and 'GET' in (getattr(route, 'methods', None) or set()) for route in app.main.app.routes))
        self.assertEqual(response.target_endpoint,notification.target_endpoint)
        db=AsyncMock()
        db.execute.side_effect=[Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=[notification])))),Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=[SimpleNamespace(fcm_token='fake',is_active=True)]))))]
        with patch('app.services.push_notification_service.fcm_service.send_multicast_notification',return_value={'success':True}) as send:
            await dispatch_pending_push_notifications(db)
            data=send.call_args.kwargs['data']
            self.assertEqual(data['landing_screen'],'notifications')
            self.assertEqual(data['action_code'],'ISSUE_RESOLVED')
            self.assertEqual(data['target_endpoint'],notification.target_endpoint)

    async def test_legacy_candidate_without_confirmed_operations_does_not_notify(self):
        db=AsyncMock()
        with patch('app.services.push_notification_service.enqueue_push_notification',AsyncMock()) as enqueue:
            space=SimpleNamespace(id=7,owner_id='u_2',name='공간')
            await _enqueue_rule_change_proposal_notification(db,space=space,local_deliberation_id=9)
            await _enqueue_rule_change_proposal_notification(db,space=space,local_deliberation_id=9)
            enqueue.assert_not_awaited()
