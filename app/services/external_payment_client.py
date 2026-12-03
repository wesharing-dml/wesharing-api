import hashlib
import hmac
import logging
import time
from typing import Any, Tuple
from urllib.parse import quote
import uuid

import httpx

from app.config.base_config import config
from app.services.external_api_logging import (
    elapsed_ms_since,
    log_external_exception,
    log_external_request,
    log_external_response,
)

logger = logging.getLogger(__name__)


def _build_signature(secret_key: str, *, timestamp_ms: str, method: str, uri: str) -> str:
    sign_target = f"{timestamp_ms}.{method.upper()}.{uri}"
    digest = hmac.new(secret_key.encode("utf-8"), sign_target.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest


async def prepare_external_payment(
    *,
    user_id: str,
    order_id: str,
    amount: int,
    method: str = "CARD",
) -> Tuple[int, Any, dict[str, Any]]:
    """
    오투플러스 외부 결제 준비 API 호출.
    POST /api/v1/payments
    """
    if not config.EXTERNAL_PAYMENT_ENABLED:
        return -1, {"code": "EXTERNAL_PAYMENT_DISABLED", "message": "외부 결제 연동이 비활성화되어 있습니다."}, {}
    if not config.EXTERNAL_PAYMENT_BASE_URL:
        return -1, {"code": "EXTERNAL_PAYMENT_BASE_URL_MISSING", "message": "외부 결제 Base URL이 설정되지 않았습니다."}, {}
    if not config.EXTERNAL_PAYMENT_SECRET_KEY:
        return -1, {"code": "EXTERNAL_PAYMENT_SECRET_KEY_MISSING", "message": "외부 결제 시크릿 키가 설정되지 않았습니다."}, {}

    uri = config.EXTERNAL_PAYMENT_PREPARE_PATH or "/api/v1/payments"
    timestamp_ms = str(int(time.time() * 1000))
    signature = _build_signature(
        config.EXTERNAL_PAYMENT_SECRET_KEY,
        timestamp_ms=timestamp_ms,
        method="POST",
        uri=uri,
    )

    headers = {
        "Content-Type": "application/json;charset=UTF-8",
        "x-wspayment-service": config.EXTERNAL_PAYMENT_SERVICE_NAME,
        "x-wspayment-timestamp": timestamp_ms,
        "x-wspayment-signature": signature,
    }
    payload = {
        "userId": user_id,
        "orderId": order_id,
        "amount": int(amount),
        "method": method,
    }
    url = f"{config.EXTERNAL_PAYMENT_BASE_URL}{uri}"
    request_meta = {
        "url": url,
        "uri": uri,
        "headers": {
            "x-wspayment-service": headers["x-wspayment-service"],
            "x-wspayment-timestamp": headers["x-wspayment-timestamp"],
            "x-wspayment-signature": headers["x-wspayment-signature"],
        },
        "payload": payload,
    }

    try:
        started_at = log_external_request(
            "EXTERNAL_PAYMENT",
            "POST",
            url,
            headers=headers,
            payload=payload,
            extra={"operation": "prepare", "uri": uri},
        )
        async with httpx.AsyncClient(timeout=config.EXTERNAL_PAYMENT_TIMEOUT_SEC) as client:
            response = await client.post(url, json=payload, headers=headers)
            try:
                body = response.json()
            except Exception:
                body = response.text
            log_external_response(
                "EXTERNAL_PAYMENT",
                "POST",
                url,
                status_code=response.status_code,
                body=body,
                elapsed_ms=elapsed_ms_since(started_at),
                extra={"operation": "prepare", "uri": uri},
            )
            return response.status_code, body, request_meta
    except httpx.TimeoutException as exc:
        log_external_exception(
            "EXTERNAL_PAYMENT",
            "POST",
            url,
            exc,
            elapsed_ms=elapsed_ms_since(locals().get("started_at")),
            extra={"operation": "prepare", "uri": uri},
        )
        logger.warning("external payment timeout: %s", exc)
        return -1, {"code": "EXTERNAL_PAYMENT_TIMEOUT", "message": str(exc)}, request_meta
    except Exception as exc:
        log_external_exception(
            "EXTERNAL_PAYMENT",
            "POST",
            url,
            exc,
            elapsed_ms=elapsed_ms_since(locals().get("started_at")),
            extra={"operation": "prepare", "uri": uri},
        )
        logger.warning("external payment error: %s", exc)
        return -1, {"code": "EXTERNAL_PAYMENT_ERROR", "message": str(exc)}, request_meta


async def confirm_external_payment(
    *,
    payment_key: str,
    order_id: str,
    amount: int,
) -> Tuple[int, Any, dict[str, Any]]:
    """
    오투플러스 외부 결제 승인 API 호출.
    POST /api/v1/payments/confirm
    """
    if not config.EXTERNAL_PAYMENT_ENABLED:
        return -1, {"code": "EXTERNAL_PAYMENT_DISABLED", "message": "외부 결제 연동이 비활성화되어 있습니다."}, {}
    if not config.EXTERNAL_PAYMENT_BASE_URL:
        return -1, {"code": "EXTERNAL_PAYMENT_BASE_URL_MISSING", "message": "외부 결제 Base URL이 설정되지 않았습니다."}, {}
    if not config.EXTERNAL_PAYMENT_SECRET_KEY:
        return -1, {"code": "EXTERNAL_PAYMENT_SECRET_KEY_MISSING", "message": "외부 결제 시크릿 키가 설정되지 않았습니다."}, {}

    uri = config.EXTERNAL_PAYMENT_CONFIRM_PATH or "/api/v1/payments/confirm"
    timestamp_ms = str(int(time.time() * 1000))
    signature = _build_signature(
        config.EXTERNAL_PAYMENT_SECRET_KEY,
        timestamp_ms=timestamp_ms,
        method="POST",
        uri=uri,
    )

    headers = {
        "Content-Type": "application/json;charset=UTF-8",
        "x-wspayment-service": config.EXTERNAL_PAYMENT_SERVICE_NAME,
        "x-wspayment-timestamp": timestamp_ms,
        "x-wspayment-signature": signature,
    }
    payload = {
        "paymentKey": payment_key,
        "orderId": order_id,
        "amount": int(amount),
    }
    url = f"{config.EXTERNAL_PAYMENT_BASE_URL}{uri}"
    request_meta = {
        "url": url,
        "uri": uri,
        "headers": {
            "x-wspayment-service": headers["x-wspayment-service"],
            "x-wspayment-timestamp": headers["x-wspayment-timestamp"],
            "x-wspayment-signature": headers["x-wspayment-signature"],
        },
        "payload": payload,
    }

    try:
        started_at = log_external_request(
            "EXTERNAL_PAYMENT",
            "POST",
            url,
            headers=headers,
            payload=payload,
            extra={"operation": "confirm", "uri": uri},
        )
        async with httpx.AsyncClient(timeout=config.EXTERNAL_PAYMENT_TIMEOUT_SEC) as client:
            response = await client.post(url, json=payload, headers=headers)
            try:
                body = response.json()
            except Exception:
                body = response.text
            log_external_response(
                "EXTERNAL_PAYMENT",
                "POST",
                url,
                status_code=response.status_code,
                body=body,
                elapsed_ms=elapsed_ms_since(started_at),
                extra={"operation": "confirm", "uri": uri},
            )
            return response.status_code, body, request_meta
    except httpx.TimeoutException as exc:
        log_external_exception(
            "EXTERNAL_PAYMENT",
            "POST",
            url,
            exc,
            elapsed_ms=elapsed_ms_since(locals().get("started_at")),
            extra={"operation": "confirm", "uri": uri},
        )
        logger.warning("external payment confirm timeout: %s", exc)
        return -1, {"code": "EXTERNAL_PAYMENT_CONFIRM_TIMEOUT", "message": str(exc)}, request_meta
    except Exception as exc:
        log_external_exception(
            "EXTERNAL_PAYMENT",
            "POST",
            url,
            exc,
            elapsed_ms=elapsed_ms_since(locals().get("started_at")),
            extra={"operation": "confirm", "uri": uri},
        )
        logger.warning("external payment confirm error: %s", exc)
        return -1, {"code": "EXTERNAL_PAYMENT_CONFIRM_ERROR", "message": str(exc)}, request_meta


async def get_external_payment_by_order_id(
    *,
    order_id: str,
) -> Tuple[int, Any, dict[str, Any]]:
    """
    오투플러스 외부 결제 조회 API 호출.
    GET /api/v1/payments/{orderId}
    """
    if not config.EXTERNAL_PAYMENT_ENABLED:
        return -1, {"code": "EXTERNAL_PAYMENT_DISABLED", "message": "외부 결제 연동이 비활성화되어 있습니다."}, {}
    if not config.EXTERNAL_PAYMENT_BASE_URL:
        return -1, {"code": "EXTERNAL_PAYMENT_BASE_URL_MISSING", "message": "외부 결제 Base URL이 설정되지 않았습니다."}, {}
    if not config.EXTERNAL_PAYMENT_SECRET_KEY:
        return -1, {"code": "EXTERNAL_PAYMENT_SECRET_KEY_MISSING", "message": "외부 결제 시크릿 키가 설정되지 않았습니다."}, {}

    order_id_encoded = quote(order_id, safe="")
    uri = f"/api/v1/payments/{order_id_encoded}"
    timestamp_ms = str(int(time.time() * 1000))
    signature = _build_signature(
        config.EXTERNAL_PAYMENT_SECRET_KEY,
        timestamp_ms=timestamp_ms,
        method="GET",
        uri=uri,
    )

    headers = {
        "x-wspayment-service": config.EXTERNAL_PAYMENT_SERVICE_NAME,
        "x-wspayment-timestamp": timestamp_ms,
        "x-wspayment-signature": signature,
    }
    url = f"{config.EXTERNAL_PAYMENT_BASE_URL}{uri}"
    request_meta = {
        "url": url,
        "uri": uri,
        "headers": headers,
        "order_id": order_id,
    }

    try:
        started_at = log_external_request(
            "EXTERNAL_PAYMENT",
            "GET",
            url,
            headers=headers,
            extra={"operation": "get", "uri": uri, "order_id": order_id},
        )
        async with httpx.AsyncClient(timeout=config.EXTERNAL_PAYMENT_TIMEOUT_SEC) as client:
            response = await client.get(url, headers=headers)
            try:
                body = response.json()
            except Exception:
                body = response.text
            log_external_response(
                "EXTERNAL_PAYMENT",
                "GET",
                url,
                status_code=response.status_code,
                body=body,
                elapsed_ms=elapsed_ms_since(started_at),
                extra={"operation": "get", "uri": uri, "order_id": order_id},
            )
            return response.status_code, body, request_meta
    except httpx.TimeoutException as exc:
        log_external_exception(
            "EXTERNAL_PAYMENT",
            "GET",
            url,
            exc,
            elapsed_ms=elapsed_ms_since(locals().get("started_at")),
            extra={"operation": "get", "uri": uri, "order_id": order_id},
        )
        logger.warning("external payment get timeout: %s", exc)
        return -1, {"code": "EXTERNAL_PAYMENT_GET_TIMEOUT", "message": str(exc)}, request_meta
    except Exception as exc:
        log_external_exception(
            "EXTERNAL_PAYMENT",
            "GET",
            url,
            exc,
            elapsed_ms=elapsed_ms_since(locals().get("started_at")),
            extra={"operation": "get", "uri": uri, "order_id": order_id},
        )
        logger.warning("external payment get error: %s", exc)
        return -1, {"code": "EXTERNAL_PAYMENT_GET_ERROR", "message": str(exc)}, request_meta


async def cancel_external_payment(
    *,
    order_id: str,
    cancel_reason: str,
    cancel_amount: int | None = None,
    idempotency_key: str | None = None,
) -> Tuple[int, Any, dict[str, Any]]:
    """
    오투플러스 외부 결제 취소 API 호출.
    POST /api/v1/payments/{orderId}/cancel
    """
    if not config.EXTERNAL_PAYMENT_ENABLED:
        return -1, {"code": "EXTERNAL_PAYMENT_DISABLED", "message": "외부 결제 연동이 비활성화되어 있습니다."}, {}
    if not config.EXTERNAL_PAYMENT_BASE_URL:
        return -1, {"code": "EXTERNAL_PAYMENT_BASE_URL_MISSING", "message": "외부 결제 Base URL이 설정되지 않았습니다."}, {}
    if not config.EXTERNAL_PAYMENT_SECRET_KEY:
        return -1, {"code": "EXTERNAL_PAYMENT_SECRET_KEY_MISSING", "message": "외부 결제 시크릿 키가 설정되지 않았습니다."}, {}

    if not idempotency_key:
        idempotency_key = str(uuid.uuid4())

    order_id_encoded = quote(order_id, safe="")
    uri = f"/api/v1/payments/{order_id_encoded}/cancel"
    timestamp_ms = str(int(time.time() * 1000))
    signature = _build_signature(
        config.EXTERNAL_PAYMENT_SECRET_KEY,
        timestamp_ms=timestamp_ms,
        method="POST",
        uri=uri,
    )

    headers = {
        "Content-Type": "application/json;charset=UTF-8",
        "x-wspayment-service": config.EXTERNAL_PAYMENT_SERVICE_NAME,
        "x-wspayment-timestamp": timestamp_ms,
        "x-wspayment-signature": signature,
    }
    payload: dict[str, Any] = {
        "cancelReason": cancel_reason,
        "idempotencyKey": idempotency_key,
    }
    if cancel_amount is not None:
        payload["cancelAmount"] = int(cancel_amount)

    url = f"{config.EXTERNAL_PAYMENT_BASE_URL}{uri}"
    request_meta = {
        "url": url,
        "uri": uri,
        "headers": headers,
        "payload": payload,
        "order_id": order_id,
    }

    try:
        started_at = log_external_request(
            "EXTERNAL_PAYMENT",
            "POST",
            url,
            headers=headers,
            payload=payload,
            extra={"operation": "cancel", "uri": uri, "order_id": order_id},
        )
        async with httpx.AsyncClient(timeout=config.EXTERNAL_PAYMENT_TIMEOUT_SEC) as client:
            response = await client.post(url, json=payload, headers=headers)
            try:
                body = response.json()
            except Exception:
                body = response.text
            log_external_response(
                "EXTERNAL_PAYMENT",
                "POST",
                url,
                status_code=response.status_code,
                body=body,
                elapsed_ms=elapsed_ms_since(started_at),
                extra={"operation": "cancel", "uri": uri, "order_id": order_id},
            )
            return response.status_code, body, request_meta
    except httpx.TimeoutException as exc:
        log_external_exception(
            "EXTERNAL_PAYMENT",
            "POST",
            url,
            exc,
            elapsed_ms=elapsed_ms_since(locals().get("started_at")),
            extra={"operation": "cancel", "uri": uri, "order_id": order_id},
        )
        logger.warning("external payment cancel timeout: %s", exc)
        return -1, {"code": "EXTERNAL_PAYMENT_CANCEL_TIMEOUT", "message": str(exc)}, request_meta
    except Exception as exc:
        log_external_exception(
            "EXTERNAL_PAYMENT",
            "POST",
            url,
            exc,
            elapsed_ms=elapsed_ms_since(locals().get("started_at")),
            extra={"operation": "cancel", "uri": uri, "order_id": order_id},
        )
        logger.warning("external payment cancel error: %s", exc)
        return -1, {"code": "EXTERNAL_PAYMENT_CANCEL_ERROR", "message": str(exc)}, request_meta
