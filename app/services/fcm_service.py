from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any

import firebase_admin
from firebase_admin import credentials, messaging

from app.config.base_config import config
from app.services.external_api_logging import (
    elapsed_ms_since,
    log_external_exception,
    log_external_request,
    log_external_response,
)

logger = logging.getLogger(__name__)


def _error_code(exc: Exception | None) -> str:
    if isinstance(exc, messaging.UnregisteredError):
        return "UNREGISTERED"
    if isinstance(exc, messaging.SenderIdMismatchError):
        return "SENDER_ID_MISMATCH"
    if isinstance(exc, messaging.ThirdPartyAuthError):
        return "THIRD_PARTY_AUTH_ERROR"
    code = getattr(exc, "code", None)
    return code if code in {
        "INVALID_ARGUMENT", "UNAUTHENTICATED", "PERMISSION_DENIED", "NOT_FOUND",
        "RESOURCE_EXHAUSTED", "INTERNAL", "UNAVAILABLE", "DEADLINE_EXCEEDED",
        "CANCELLED", "UNKNOWN",
    } else "UNKNOWN_ERROR"


def is_fcm_ready() -> bool:
    return bool(config.FCM_ENABLED and (config.FCM_CREDENTIALS_FILE or config.FCM_CREDENTIALS_JSON))


def initialize_fcm() -> bool:
    if not is_fcm_ready():
        return False
    try:
        firebase_admin.get_app()
        return True
    except ValueError:
        pass

    try:
        if config.FCM_CREDENTIALS_JSON:
            cred_info = json.loads(config.FCM_CREDENTIALS_JSON)
            cred = credentials.Certificate(cred_info)
        else:
            cred = credentials.Certificate(config.FCM_CREDENTIALS_FILE)
        firebase_admin.initialize_app(cred, {"projectId": config.FCM_PROJECT_ID or None})
        return True
    except Exception as exc:
        logger.warning("FCM initialization skipped: %s", exc)
        return False


def send_multicast_notification(
    *,
    tokens: list[str],
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    tokens = [token.strip() for token in tokens if isinstance(token, str) and token.strip()]
    if not tokens:
        return {"success": False, "reason": "NO_TOKENS", "success_count": 0, "failure_count": 0}

    if not initialize_fcm():
        return {"success": False, "reason": "FCM_NOT_CONFIGURED", "success_count": 0, "failure_count": len(tokens)}

    string_data = {key: json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value for key, value in (data or {}).items()}
    message = messaging.MulticastMessage(
        tokens=tokens,
        notification=messaging.Notification(title=title, body=body),
        data=string_data,
    )

    target = "firebase_admin.messaging.send_each_for_multicast"
    started_at = log_external_request(
        "FCM",
        "SEND_MULTICAST",
        target,
        payload={
            "title": title,
            "body": body,
            "data": data,
            "token_count": len(tokens),
            "dry_run": config.FCM_DRY_RUN,
        },
    )
    try:
        response = messaging.send_each_for_multicast(message, dry_run=config.FCM_DRY_RUN)
        # Return only response positions/codes; registration tokens never leave this call.
        token_results = [
            {"index": index, "success": item.success,
             "error_code": None if item.success else _error_code(item.exception)}
            for index, item in enumerate(getattr(response, "responses", []))
        ]
        failures = Counter(item["error_code"] for item in token_results if not item["success"])
        reason = ("FCM_PARTIAL_FAILURE" if response.success_count else
                  next(iter(failures)) if len(failures) == 1 else "FCM_MULTIPLE_ERRORS") if failures else None
        result = {
            "success": response.success_count > 0,
            "reason": reason,
            "success_count": response.success_count,
            "failure_count": response.failure_count,
            "token_results": token_results,
            "dry_run": bool(config.FCM_DRY_RUN),
        }
        if failures:
            logger.warning(json.dumps({"event": "fcm_delivery_failure", "error_counts": dict(failures),
                "success_count": response.success_count, "failure_count": response.failure_count}),
                extra={"_payload_free": True})
        log_external_response(
            "FCM",
            "SEND_MULTICAST",
            target,
            status_code="OK",
            body=result,
            elapsed_ms=elapsed_ms_since(started_at),
        )
        return result
    except Exception as exc:
        log_external_exception(
            "FCM",
            "SEND_MULTICAST",
            target,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"token_count": len(tokens), "dry_run": config.FCM_DRY_RUN},
        )
        code = _error_code(exc)
        logger.warning(json.dumps({"event": "fcm_send_failure", "error_code": code,
            "failure_count": len(tokens)}), extra={"_payload_free": True})
        return {"success": False, "reason": code, "success_count": 0, "failure_count": len(tokens)}
