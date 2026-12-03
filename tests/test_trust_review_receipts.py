import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import app.main  # Register all ORM models as on API startup.
from app.routes.trust import _build_receipt_items, get_trust_receipt_preview, get_trust_receipt_download_url
from app.services.proof_package_pdf_service import _payment_rows


class ReviewReceiptTests(unittest.IsolatedAsyncioTestCase):
    async def test_participant_review_preview_and_download_are_available(self):
        now = datetime(2026, 9, 30)
        attendance = SimpleNamespace(id=595, event_id=1173, user_id=111, checked_out_at=now, metadata_json={})
        event = SimpleNamespace(id=1173, proposer_id=109, title='함께 피어참여 0930', activity_date='2026-09-30')
        participant = SimpleNamespace(nickname='C일반참여자', email='test@example.com')
        space = SimpleNamespace(name='데브 공간')
        db = AsyncMock()
        db.execute.return_value.one_or_none = Mock(return_value=(attendance, event, space, participant))
        db.scalar.return_value = True
        args = dict(receipt_id='attendance-595:EVENT_REVIEW_RECEIPT', locale='ko', user_data={'user_id':109}, db=db)
        with patch('app.routes.trust.build_attendance_receipt_preview_rows', AsyncMock(return_value=[('작성자', 'C일반참여자'), ('내용', '재밌어요')])):
            preview = await get_trust_receipt_preview(**args)
            self.assertEqual(preview.rows[0].value, 'C일반참여자')
        with patch('app.routes.trust.generate_attendance_receipt_pdf', AsyncMock(return_value=b'pdf')), patch('app.routes.trust.S3FileUtil') as s3:
            s3.return_value.generate_download_presigned_url.return_value = 'https://example.com/review.pdf'
            response = await get_trust_receipt_download_url(**args)
            self.assertTrue(response.can_download)
            db.commit.assert_awaited_once()
        db.scalar.return_value = False
        with self.assertRaises(Exception) as error:
            await get_trust_receipt_preview(**args)
        self.assertEqual(error.exception.status_code, 404)

    def test_payment_review_author_and_selection_stay_with_payer(self):
        now = datetime(2026, 9, 30)
        proposer = SimpleNamespace(nickname='제안자')
        payer = SimpleNamespace(nickname='참여자')
        event = SimpleNamespace(id=1, proposer_id=109, proposer=proposer, space=SimpleNamespace(name='공간'), title='모임', activity_date='2026-09-30')
        payment = SimpleNamespace(id=1, event=event, user_id=109, user=proposer, updated_at=now, created_at=now, external_payment_payload={}, final_amount=0, currency='KRW')
        self.assertEqual(_build_receipt_items(payment, allowed_receipt_types={'EVENT_REVIEW_RECEIPT'}), [])
        payment.user_id, payment.user = 111, payer
        items = _build_receipt_items(payment, allowed_receipt_types={'EVENT_REVIEW_RECEIPT', 'SPACE_REVIEW_RECEIPT'})
        self.assertEqual([(i.receipt_type, i.issuer_name) for i in items], [('EVENT_REVIEW_RECEIPT', '참여자')])
        context = dict(payment=payment, event=event, space=event.space, proposer=proposer, payer=payer, reviews=[SimpleNamespace(user_id=107, one_line_comment='다른 사람의 리뷰')])
        rows = dict(_payment_rows('EVENT_REVIEW_RECEIPT', context))
        self.assertEqual(rows['작성 상태'], '리뷰 미작성')
        self.assertNotEqual(rows['내용'], '다른 사람의 리뷰')


if __name__ == '__main__':
    unittest.main()
