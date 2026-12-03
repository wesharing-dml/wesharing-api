"""Allowlisted AUTHLEDGER diagnostics. Never inspect trace info or payloads."""
import json
import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from uuid import uuid4

try:
    from app.services.request_diagnostics import current, logger
except ModuleNotFoundError as exc:
    if exc.name != "app.services.request_diagnostics":
        raise
    # Older deployments have no request-wide diagnostics yet.
    current = ContextVar("authledger_request_context", default=None)
    logger = logging.getLogger("app.diagnostics")

flow_id = ContextVar("authledger_flow_id", default=None)
ACTIONS = {"contract", "issue", "verify", "revoke"}
STAGES = {"background", "db_load_lock", "contract", "usage_proof", "db_commit"}
TRANSPORT = {
    "connection.connect_tcp", "connection.start_tls",
    "http11.send_request_headers", "http11.send_request_body",
    "http11.receive_response_headers", "http11.receive_response_body",
    "http2.send_request_headers", "http2.send_request_body",
    "http2.receive_response_headers", "http2.receive_response_body",
}


def emit(event, **fields):
    state = current.get()
    logger.info(json.dumps({"event": event, "request_id": state["request_id"] if state else None,
                            "flow_id": flow_id.get(), **fields}))


@contextmanager
def stage(name):
    if name not in STAGES:
        raise ValueError("Unknown diagnostic stage")
    started = time.perf_counter()
    emit("payment_proof_stage", stage=name, outcome="started")
    try:
        yield
    except BaseException as exc:
        emit("payment_proof_stage", stage=name, outcome="failed", error_type=type(exc).__name__,
             elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
        raise
    else:
        emit("payment_proof_stage", stage=name, outcome="completed",
             elapsed_ms=round((time.perf_counter() - started) * 1000, 2))


def traced_payment_proof(function):
    @wraps(function)
    async def wrapped(*args, **kwargs):
        token = flow_id.set(str(uuid4()))
        try:
            with stage("background"):
                return await function(*args, **kwargs)
        finally:
            flow_id.reset(token)
    return wrapped


class AuthledgerTrace:
    def __init__(self, action, timeout):
        self.action = action if action in ACTIONS else "other"
        self.call_id = str(uuid4())
        self.started = time.perf_counter()
        self.pending = {}
        self.last_completed = None
        self.request_body_sent = False
        self.response_headers_received = False
        self.record("started", timeout_seconds=timeout)

    def record(self, outcome, **fields):
        emit("authledger_call", call_id=self.call_id, action=self.action, outcome=outcome,
             elapsed_ms=round((time.perf_counter() - self.started) * 1000, 2), **fields)

    async def trace(self, name, info):
        # info can contain hostnames, sockets, headers and exceptions. Never read it.
        phase, _, outcome = name.rpartition(".")
        if phase not in TRANSPORT or outcome not in {"started", "complete", "failed"}:
            return
        now = time.perf_counter()
        if outcome == "started":
            self.pending[phase] = now
        elapsed = round((now - self.pending.get(phase, now)) * 1000, 2)
        if outcome == "complete":
            self.last_completed = phase
            self.pending.pop(phase, None)
            self.request_body_sent |= phase.endswith("send_request_body")
            self.response_headers_received |= phase.endswith("receive_response_headers")
        self.record("transport", stage=phase, stage_outcome=outcome, stage_ms=elapsed)

    def finish(self, *, status=None, succeeded=None, exc=None):
        fields = {"status": status, "succeeded": succeeded,
                  "last_completed_stage": self.last_completed,
                  "pending_stages": sorted(self.pending),
                  "request_body_sent": self.request_body_sent,
                  "response_headers_received": self.response_headers_received,
                  "remote_outcome": "unknown" if exc else "response_received"}
        if exc is not None:
            fields["error_type"] = type(exc).__name__
        self.record("failed" if exc else "completed", **fields)


def response_succeeded(status, body):
    """Diagnostic classification only; never changes client return values."""
    if not 200 <= status < 300:
        return False
    if not isinstance(body, dict):
        return True
    layers = [body]
    if isinstance(body.get("data"), dict):
        layers.append(body["data"])
    for layer in layers:
        if layer.get("errorMessage") or layer.get("errorCode") not in (None, "", 0, "0"):
            return False
        if any(layer.get(key) is False for key in ("verified", "isVerified", "valid", "success")):
            return False
        code = layer.get("resultCode") or layer.get("code")
        if code is not None and str(code) != "200":
            return False
    return True
