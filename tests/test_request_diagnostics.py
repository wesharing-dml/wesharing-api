"""Synthetic privacy, timing, streaming and context isolation checks."""

import asyncio
import io
import json
import logging
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import IntegrityError

from app.middlewares.request_logging import RequestLoggingMiddleware
from app.services import request_diagnostics as diag
from app.services.external_api_logging import log_external_exception, log_external_request, log_external_response

PRIVATE = "synthetic-private-person@example.com"
COORD = "37.123456"


class RequestDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = FastAPI(default_response_class=diag.DiagnosticJSONResponse)
        self.app.add_middleware(RequestLoggingMiddleware)
        self.enterContext(patch.object(diag, "new_state", side_effect=lambda: {"request_id": "00000000-0000-0000-0000-000000000000", "phases": {}}))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://fixture")
        self.addAsyncCleanup(self.client.aclose)

    async def test_full_response_timing_uses_route_and_never_payloads(self):
        @self.app.post("/fixture/{name}")
        async def endpoint(request: Request):
            body = await request.json()
            with diag.measure("space_scan"):
                await asyncio.sleep(0.001)
            return {"echo": body}

        with self.assertLogs("app.diagnostics", level="INFO") as capture:
            response = await self.client.post(
                "/fixture/" + PRIVATE + "?email=" + PRIVATE + "&latitude=" + COORD,
                json={"email": PRIVATE, "nickname": PRIVATE, "phone": PRIVATE, "token": PRIVATE},
                headers={"Authorization": "Bearer " + PRIVATE},
            )
        text = "\n".join(capture.output)
        self.assertNotIn(PRIVATE, text)
        self.assertNotIn(COORD, text)
        record = json.loads(capture.records[-1].getMessage())
        self.assertEqual(record["route"], "/fixture/{name}")
        self.assertEqual(record["status"], 200)
        self.assertIn("space_scan", record["phases"])
        self.assertIn("json_encode", record["phases"])
        self.assertGreater(record["response_bytes"], 0)
        self.assertEqual(response.json()["echo"]["email"], PRIVATE)
        self.assertIsNone(diag.current.get())

    async def test_streaming_error_response_is_not_buffered_or_changed(self):
        emitted = []

        @self.app.get("/stream")
        async def endpoint():
            async def chunks():
                for value in [PRIVATE.encode(), b"-second"]:
                    emitted.append(value)
                    yield value
                    await asyncio.sleep(0)

            return StreamingResponse(chunks(), status_code=500)

        with self.assertLogs("app.diagnostics", level="INFO") as capture:
            response = await self.client.get("/stream")
        self.assertEqual(response.content, PRIVATE.encode() + b"-second")
        self.assertEqual(len(emitted), 2)
        self.assertNotIn(PRIVATE, "\n".join(capture.output))
        self.assertEqual(json.loads(capture.records[-1].getMessage())["response_bytes"], len(response.content))

    async def test_exception_keeps_type_and_stack_without_sql_parameters(self):
        @self.app.get("/broken")
        async def endpoint():
            raise IntegrityError("SELECT synthetic", {"email": PRIVATE}, RuntimeError(PRIVATE))

        with self.assertLogs("app.diagnostics", level="INFO") as capture:
            with self.assertRaises(IntegrityError):
                await self.client.get("/broken")
        output = "\n".join(capture.output)
        self.assertNotIn(PRIVATE, output)
        self.assertNotIn("SELECT synthetic", output)
        record = json.loads(capture.records[-1].getMessage())
        self.assertIn("IntegrityError", record["error_types"])
        self.assertTrue(record["stack"])
        self.assertEqual(record["status"], 500)
        self.assertIsNone(diag.current.get())

    async def test_cancelled_request_resets_context(self):
        @self.app.get("/cancel")
        async def endpoint():
            raise asyncio.CancelledError()

        with self.assertLogs("app.diagnostics", level="INFO") as capture:
            with self.assertRaises(asyncio.CancelledError):
                await self.client.get("/cancel")
        self.assertEqual(json.loads(capture.records[-1].getMessage())["status"], 499)
        self.assertNotIn("CancelledError", "\n".join(capture.output))
        self.assertIsNone(diag.current.get())

    async def test_concurrent_requests_do_not_share_phases(self):
        @self.app.get("/parallel/{count}")
        async def endpoint(count: int):
            diag.add_phase("db_driver", count)
            await asyncio.sleep(0.005)
            return {"ok": True}

        with self.assertLogs("app.diagnostics", level="INFO") as capture:
            await asyncio.gather(self.client.get("/parallel/3"), self.client.get("/parallel/7"))
        timings = [json.loads(r.getMessage())["phases"]["db_driver"]["ms"] for r in capture.records]
        self.assertCountEqual(timings, [3, 7])

    async def test_external_logging_discards_url_headers_params_and_body(self):
        with self.assertLogs("app.diagnostics", level="INFO") as capture:
            started = log_external_request(
                "API_AND_D", "POST", "https://" + PRIVATE, headers={"Authorization": PRIVATE}, params={"lat": COORD}, payload={"nickname": PRIVATE}
            )
            log_external_response(
                "API_AND_D", "POST", "https://" + PRIVATE, status_code=500, body={"email": PRIVATE}, elapsed_ms=5, extra={"private": PRIVATE}
            )
            try:
                raise RuntimeError(PRIVATE)
            except RuntimeError as exc:
                log_external_exception("API_AND_D", "POST", "https://" + PRIVATE, exc, elapsed_ms=10)
        self.assertIsInstance(started, float)
        output = "\n".join(capture.output)
        self.assertNotIn(PRIVATE, output)
        self.assertNotIn(COORD, output)
        self.assertIn("RuntimeError", output)

    async def test_loop_monitor_detects_synthetic_block_without_external_io(self):
        diag.start_loop_monitor()
        try:
            time.sleep(0.31)
            await asyncio.sleep(0.01)
            self.assertGreater(diag._lag_ms, 30)
        finally:
            diag.stop_loop_monitor()


class LogSafetyTests(unittest.TestCase):
    def test_handler_filter_removes_sql_exception_and_legacy_values(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(diag.PayloadFreeLogFilter())
        log = logging.getLogger("synthetic.privacy")
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False
        try:
            try:
                raise IntegrityError("SQL " + PRIVATE, {"email": PRIVATE}, RuntimeError(PRIVATE))
            except IntegrityError:
                log.error("database params=%s", PRIVATE, exc_info=sys.exc_info())
                log.error("formatted traceback: " + PRIVATE)
            log.info("email=%s latitude=%s", PRIVATE, COORD)
        finally:
            log.removeHandler(handler)
        self.assertNotIn(PRIVATE, stream.getvalue())
        self.assertNotIn(COORD, stream.getvalue())
        self.assertIn("IntegrityError", stream.getvalue())
        self.assertIn("stack", stream.getvalue())

    def test_uvicorn_raw_access_record_is_suppressed(self):
        record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "GET /?email=%s&lat=%s", (PRIVATE, COORD), None)
        self.assertFalse(diag.PayloadFreeLogFilter().filter(record))

    def test_healthy_uvicorn_startup_does_not_match_existing_error_filter(self):
        record = logging.LogRecord("uvicorn.error", logging.INFO, "/app/server.py", 83, "Started process", (), None, "_serve")
        diag.PayloadFreeLogFilter().filter(record)
        text = logging.Formatter("%(levelname)s:%(name)s:%(message)s").format(record)
        self.assertFalse(any(word in text for word in ["error", "ERROR", "Error", "critical", "CRITICAL"]))

    def test_real_errors_still_match_existing_filter(self):
        record = logging.LogRecord("uvicorn.error", logging.ERROR, "/app/server.py", 83, PRIVATE, (), None, "_serve")
        diag.PayloadFreeLogFilter().filter(record)
        text = logging.Formatter("%(levelname)s:%(name)s:%(message)s").format(record)
        self.assertIn("ERROR", text)
        self.assertNotIn(PRIVATE, text)
        state = {"request_id": "00000000-0000-0000-0000-000000000001", "phases": {}}
        with patch.object(diag.logger, "log") as emit:
            diag.report(state, route="/fixed", method="GET", status=500, elapsed_ms=1, header_ms=1, response_bytes=0)
        self.assertEqual(emit.call_args.args[0], logging.ERROR)

    def test_no_direct_traceback_print_bypasses_log_safety(self):
        for path in Path("app").rglob("*.py"):
            self.assertNotIn("traceback.print_exc(", path.read_text(), str(path))

    def test_sampling_keeps_slow_and_error_requests(self):
        state = {"request_id": "00000000-0000-0000-0000-000000000001", "phases": {}}
        with patch.object(diag.logger, "log") as emit:
            for elapsed, status in [(10, 200), (1000, 200), (1, 500)]:
                diag.report(state, route="/fixed/{id}", method="GET", status=status, elapsed_ms=elapsed, header_ms=1, response_bytes=0)
        self.assertEqual(emit.call_count, 2)
