"""No provider calls or real documents; all bodies and names are synthetic."""
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch
import httpx
from app.services import space_verification_ocr_service as shared
from app.services import talent_verification_ocr_service as talent

PRIVATE='synthetic-private-key-document@example.invalid'

class VisionAccessFailureTests(unittest.IsolatedAsyncioTestCase):
    def result(self,status=403):
        return {'status':'CONFIG_REQUIRED','source':'GOOGLE_VISION','text':'','confidence':0.0,
                'reasons':['GOOGLE_VISION_REQUEST_FAILED:HTTPStatusError'],
                'technical_error':shared.vision_technical_error(status,'HTTPStatusError')}

    async def test_three_jpegs_stop_after_request_wide_access_denial(self):
        for status,expected in [(401,1),(403,1),(429,3),(503,3)]:
            with self.subTest(status=status),patch.object(talent.config,'TALENT_VERIFICATION_OCR_ENABLED',True),patch.object(talent,'_extract_text',new_callable=AsyncMock,return_value=self.result(status)) as extract:
                result=await talent.review_official_talent_verification_documents(applicant=None,talent_name='synthetic',talent_category=None,
                    files=[{'body':b'synthetic','content_type':'image/jpeg','filename':'synthetic'}]*3)
            self.assertEqual(extract.await_count,expected)
            self.assertEqual(result['status'],'TECHNICAL_ERROR')
            self.assertEqual(result['technical_error']['retryable'],status in [429,503])

    async def test_pdf_pages_stop_for_access_error_but_not_transient_error(self):
        for status,expected in [(403,1),(503,3)]:
            with self.subTest(status=status),patch.object(shared,'_render_pdf_pages_to_png',return_value=[b'synthetic']*3),patch.object(shared,'_extract_image_text_with_google_vision',new_callable=AsyncMock,return_value=self.result(status)) as extract:
                result=await shared._extract_pdf_image_text_with_google_vision(b'synthetic-pdf')
            self.assertEqual(extract.await_count,expected)
            self.assertEqual(result['technical_error']['http_status'],status)

    async def test_ordinary_document_rejection_does_not_skip_a_later_approved_file(self):
        approved={'status':'APPROVED','filename':'synthetic','extracted':{},'field_confidences':{},'checks':{},'reasons':[]}
        with patch.object(talent.config,'TALENT_VERIFICATION_OCR_ENABLED',True),patch.object(talent,'_review_single_file',new_callable=AsyncMock,
             side_effect=[{'status':'REJECTED','reasons':[]},approved]) as review:
            result=await talent.review_official_talent_verification_documents(applicant=None,talent_name='synthetic',talent_category=None,files=[{},{}])
        self.assertEqual(review.await_count,2)
        self.assertEqual(result['status'],'APPROVED')

    async def test_google_reason_allowlist_without_message_metadata_or_secret(self):
        request=httpx.Request('POST','https://synthetic.invalid/?key='+PRIVATE,content=PRIVATE)
        body={'error':{'message':PRIVATE,'details':[{'@type':'type.googleapis.com/google.rpc.ErrorInfo','reason':'API_KEY_SERVICE_BLOCKED','metadata':{'credential':PRIVATE}}]}}
        response=httpx.Response(403,request=request,json=body)
        fake=AsyncMock();fake.__aenter__.return_value.post.return_value=response
        with patch.object(shared.httpx,'AsyncClient',return_value=fake),self.assertLogs('app.diagnostics','ERROR') as capture:
            result=await shared._extract_image_text_with_google_vision(b'synthetic')
        record=json.loads(capture.records[0].getMessage())
        self.assertEqual(record['provider_reason'],'API_KEY_SERVICE_BLOCKED')
        self.assertEqual(set(record),{'event','provider','http_status','error_type','provider_reason'})
        self.assertNotIn(PRIVATE,json.dumps(record)+json.dumps(result))
        self.assertFalse(result['technical_error']['retryable'])
        fake.__aenter__.return_value.post.assert_awaited_once()

    def test_unknown_and_malformed_reasons_never_leak_or_change_error_classification(self):
        for body in [{'error':{'details':[{'@type':'type.googleapis.com/google.rpc.ErrorInfo','reason':PRIVATE}]}},
                     {'error':{'details':[{'@type':'other','reason':'SERVICE_DISABLED'}]}},
                     {'error':{'details':[{'@type':'type.googleapis.com/google.rpc.ErrorInfo','reason':[]}]}},
                     [],None,{'error':[]},{'error':{'details':PRIVATE}}]:
            with self.subTest(body_type=type(body).__name__):self.assertIsNone(shared._safe_vision_error_reason(Mock(json=Mock(return_value=body))))
        self.assertIsNone(shared._safe_vision_error_reason(Mock(json=Mock(side_effect=ValueError(PRIVATE)))))
