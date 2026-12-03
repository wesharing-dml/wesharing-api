"""External call timings only: no URL, headers, params, payload or response body."""

import json
import time
from contextvars import ContextVar

from app.config.base_config import config
from app.services.request_diagnostics import add_phase, current, error_fields, logger

SERVICES = {"API_AND_D", "AUTHLEDGER", "EXTERNAL_PAYMENT", "FCM", "KAKAO_MAP", "KAKAO_OAUTH", "NAVER_OAUTH", "GOOGLE_OAUTH", "APPLE_OAUTH"}
APIND_CURRENT_BULK_PATH = "/api/rule-change-proposals/current/bulk"
external_call_worker: ContextVar[str | None] = ContextVar("external_call_worker", default=None)
_ENVIRONMENT_LABELS = {"dev": "DEV", "develop": "DEV", "stage": "STAGE", "staging": "STAGE", "prod": "PROD", "production": "PROD"}


def elapsed_ms_since(started_at):
    return round((time.perf_counter() - started_at) * 1000, 2) if started_at is not None else None


def log_external_request(service, method, url, *, headers=None, params=None, payload=None, extra=None):
    return time.perf_counter()


def _record(service, method, status_code, elapsed_ms, exc=None, *, extra=None):
    if elapsed_ms is not None:
        add_phase("external", elapsed_ms)
    state = current.get()
    if exc is None and (elapsed_ms or 0) < 1000 and isinstance(status_code, int) and 200 <= status_code < 400:
        return
    fields = {
        "event": "external_timing",
        "service": service if service in SERVICES else "external",
        "method": method if method in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"} else "other",
        "status": status_code if type(status_code) is int else None,
        "elapsed_ms": elapsed_ms,
        "request_id": state["request_id"] if state else None,
    }
    if service == "API_AND_D" and method == "POST" and extra and extra.get("path") == APIND_CURRENT_BULK_PATH:
        fields.update(
            environment=_ENVIRONMENT_LABELS.get(config.ENV_PROFILE.strip().lower())
            or _ENVIRONMENT_LABELS.get(config.ENVIRONMENT.strip().lower(), "UNKNOWN"),
            worker=external_call_worker.get() or ("api" if state else "background"),
            path=APIND_CURRENT_BULK_PATH,
        )
    if exc is not None:
        fields.update(error_fields(exc))
    emit = logger.error if (type(status_code) is int and status_code >= 500) or exc is not None else logger.warning
    emit(json.dumps(fields))


def log_external_response(service, method, url, *, status_code=None, body=None, elapsed_ms=None, extra=None):
    _record(service, method, status_code, elapsed_ms, extra=extra)


def log_external_exception(service, method, url, exc, *, elapsed_ms=None, extra=None):
    _record(service, method, None, elapsed_ms, exc, extra=extra)
