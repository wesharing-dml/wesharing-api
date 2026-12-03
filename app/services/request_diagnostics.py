"""Payload-free request timings. Phase values overlap; they are not additive."""

import asyncio
import json
import logging
import sys
import time
import traceback
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4

from fastapi.responses import JSONResponse

logger = logging.getLogger("app.diagnostics")
current: ContextVar[dict | None] = ContextVar("request_diagnostics", default=None)
PHASES = {
    "db_execute",
    "db_driver",
    "external",
    "ses",
    "space_scan",
    "space_filter",
    "space_hydrate",
    "space_serialize",
    "json_encode",
    "response_send",
}
_loop_handle = None
_lag_ms = 0.0
_lag_window = 0.0


def add_phase(name, elapsed_ms):
    state = current.get()
    if state is not None and name in PHASES:
        entry = state["phases"].setdefault(name, {"ms": 0.0, "count": 0})
        entry["ms"] += max(0, elapsed_ms)
        entry["count"] += 1


@contextmanager
def measure(name):
    started = time.perf_counter()
    try:
        yield
    finally:
        add_phase(name, (time.perf_counter() - started) * 1000)


def error_fields(exc):
    types, frames, seen = [], [], set()
    while exc is not None and id(exc) not in seen and len(types) < 5:
        seen.add(id(exc))
        types.append(type(exc).__name__)
        frames.extend(
            {"file": f.filename.rsplit("/", 1)[-1], "line": f.lineno, "function": f.name} for f in traceback.extract_tb(exc.__traceback__)[-12:]
        )
        exc = exc.__cause__ or exc.__context__
    return {"error_types": types, "stack": frames}


class PayloadFreeLogFilter(logging.Filter):
    """Keep legacy log sites/types/stacks, never their arbitrary message values."""

    def filter(self, record):
        if getattr(record, "_payload_free", False):
            return True
        if record.name == "uvicorn.access":
            return False  # Our request record supplies the normalized route.
        if record.name == "uvicorn.error":
            # The existing subscription searches message text for "error".
            # Keep ERROR severity, but do not label healthy startup as an error.
            record.name = "uvicorn.server"
        if record.name in {"app.diagnostics", "app.services.auth_session_service", "app.middlewares.request_logging"} and not record.exc_info:
            return True
        fields = {"event": "legacy_log", "logger": record.name, "file": record.filename, "line": record.lineno, "function": record.funcName}
        state = current.get()
        if state:
            fields["request_id"] = state["request_id"]
        active_exception = record.exc_info[1] if record.exc_info else (sys.exception() if record.levelno >= logging.WARNING else None)
        if isinstance(active_exception, BaseException):
            fields.update(error_fields(active_exception))
        else:
            for arg in record.args if isinstance(record.args, tuple) else ():
                if isinstance(arg, BaseException):
                    fields.update(error_fields(arg))
                    break
        record._payload_free = True
        record.msg, record.args = json.dumps(fields), ()
        record.exc_info = record.exc_text = record.stack_info = None
        return True


def install_log_safety():
    for log in [logging.getLogger(), logging.getLogger("uvicorn"), logging.getLogger("uvicorn.error"), logging.getLogger("uvicorn.access")]:
        for handler in log.handlers:
            if not any(isinstance(f, PayloadFreeLogFilter) for f in handler.filters):
                handler.addFilter(PayloadFreeLogFilter())


def start_loop_monitor():
    global _loop_handle
    if _loop_handle is not None:
        return
    loop = asyncio.get_running_loop()

    def tick(expected):
        global _loop_handle, _lag_ms, _lag_window
        now = loop.time()
        if now - _lag_window > 5:
            _lag_ms, _lag_window = 0.0, now
        _lag_ms = max(_lag_ms, (now - expected) * 1000)
        _loop_handle = loop.call_later(0.25, tick, now + 0.25)

    _loop_handle = loop.call_later(0.25, tick, loop.time() + 0.25)


def stop_loop_monitor():
    global _loop_handle
    if _loop_handle is not None:
        _loop_handle.cancel()
        _loop_handle = None


def new_state():
    return {"request_id": str(uuid4()), "phases": {}}


def report(state, *, route, method, status, elapsed_ms, header_ms, response_bytes, exc=None):
    # Every slow/error request; 1% of successful requests. No raw URL or inputs.
    sampled = int(state["request_id"].replace("-", "")[-8:], 16) % 100 == 0
    if elapsed_ms < 1000 and status < 400 and not sampled:
        return
    fields = {
        "event": "request_timing",
        "request_id": state["request_id"],
        "route": route,
        "method": method,
        "status": status,
        "elapsed_ms": round(elapsed_ms, 2),
        "header_ms": round(header_ms, 2),
        "response_bytes": response_bytes,
        "process_loop_lag_recent_ms": round(_lag_ms, 2),
        "phases": {k: {"ms": round(v["ms"], 2), "count": v["count"]} for k, v in state["phases"].items()},
    }
    from app.config.db import async_engine

    pool = async_engine.pool
    if hasattr(pool, "checkedout"):
        fields["db_pool"] = {"size": pool.size(), "checkedout": pool.checkedout(), "overflow": pool.overflow()}
    if exc is not None and status != 499:
        fields.update(error_fields(exc))
    logger.log(logging.ERROR if status >= 500 else logging.INFO, json.dumps(fields))


class DiagnosticJSONResponse(JSONResponse):
    def render(self, content):
        with measure("json_encode"):
            return super().render(content)
