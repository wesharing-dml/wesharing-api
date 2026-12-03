"""Synthetic only: no OCR network, documents, tokens, pushes, or DB."""
import io
import json
import logging
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from app.services import space_verification_ocr_service as ocr
from app.workers.push_dispatch_worker import configure_logging
from app.workers.continuous_service_worker import configure_logging as configure_continuous_logging

PRIVATE = "synthetic-secret-body-key-document@example.invalid"


def alert_matches(line):
    # Existing worker filter: ?error ?ERROR ?Error ?critical ?CRITICAL
    return any(word in line for word in ("error", "ERROR", "Error", "critical", "CRITICAL"))


class OCRSafeLoggingTests(unittest.IsolatedAsyncioTestCase):
    async def failure(self, exc):
        client = AsyncMock()
        client.__aenter__.return_value.post.side_effect = exc
        with patch.object(ocr.httpx, "AsyncClient", return_value=client), self.assertLogs("app.diagnostics", "ERROR") as logs:
            result = await ocr._extract_image_text_with_google_vision(PRIVATE.encode())
        text = "\n".join(logs.output)
        self.assertNotIn(PRIVATE, text)
        self.assertNotIn("https://", text)
        self.assertNotIn("stack", text)
        record = json.loads(logs.records[0].getMessage())
        self.assertEqual(set(record), {"event", "provider", "http_status", "error_type"})
        self.assertTrue(alert_matches(text))
        technical = result.pop("technical_error")
        self.assertIsInstance(technical, dict)
        self.assertEqual(result, {"status": "CONFIG_REQUIRED", "source": "GOOGLE_VISION", "text": "",
                                  "confidence": 0.0, "reasons": ["GOOGLE_VISION_REQUEST_FAILED:" + record["error_type"]]})
        return record

    async def test_http_status_only_no_response_body_or_request_key(self):
        for status in (400, 403, 429, 500, 503):
            request = httpx.Request("POST", "https://example.invalid/?key=" + PRIVATE, content=PRIVATE)
            response = httpx.Response(status, request=request, text=PRIVATE)
            record = await self.failure(httpx.HTTPStatusError(PRIVATE, request=request, response=response))
            self.assertEqual(record["http_status"], status)
            self.assertEqual(record["error_type"], "HTTPStatusError")

    async def test_out_of_range_http_status_is_not_logged(self):
        request = httpx.Request("POST", "https://example.invalid/?key=" + PRIVATE)
        response = httpx.Response(600, request=request)
        record = await self.failure(httpx.HTTPStatusError(PRIVATE, request=request, response=response))
        self.assertIsNone(record["http_status"])

    async def test_timeout_and_unknown_exception_do_not_log_message(self):
        for exc, kind in ((httpx.ReadTimeout(PRIVATE), "TimeoutException"), (httpx.ConnectError(PRIVATE), "RequestError"), (ValueError(PRIVATE), "Exception")):
            record = await self.failure(exc)
            self.assertIsNone(record["http_status"])
            self.assertEqual(record["error_type"], kind)

    async def test_success_contract_unchanged_without_error_record(self):
        response = Mock()
        response.json.return_value = {"responses": [{"fullTextAnnotation": {"text": "synthetic"}}]}
        client = AsyncMock()
        client.__aenter__.return_value.post.return_value = response
        with patch.object(ocr.httpx, "AsyncClient", return_value=client), patch.object(ocr.diagnostic_logger, "error") as log:
            result = await ocr._extract_image_text_with_google_vision(b"synthetic")
        self.assertEqual(result["status"], "OK")
        log.assert_not_called()


class WorkerSafeLoggingTests(unittest.TestCase):
    def assert_entry_configuration(self, configure):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
        root = logging.getLogger()
        logger = logging.getLogger("synthetic_legacy_fcm")
        with patch.object(root, "handlers", [handler]), patch.object(root, "level", logging.INFO):
            configure()
            configure()  # idempotent installation
            def send_push_to_tokens():
                logger.info("FCM payload=%s", {"body": PRIVATE, "reason": "GOOGLE_VISION_REQUEST_FAILED:HTTPStatusError"})
            send_push_to_tokens()
            info = stream.getvalue()
            self.assertNotIn(PRIVATE, info)
            self.assertNotIn("HTTPStatusError", info)
            self.assertFalse(alert_matches(info))
            stream.seek(0)
            stream.truncate(0)
            try:
                raise RuntimeError(PRIVATE)
            except RuntimeError:
                logger.exception("FCM failed payload=%s", PRIVATE)
            error = stream.getvalue()
            self.assertTrue(alert_matches(error))
            self.assertIn("ERROR:", error)
            self.assertIn("RuntimeError", error)
            self.assertNotIn(PRIVATE, error)

    def test_push_entry_redacts_payload_and_retains_error(self):
        self.assert_entry_configuration(configure_logging)

    def test_actual_continuous_entry_redacts_payload_and_retains_error(self):
        self.assert_entry_configuration(configure_continuous_logging)
