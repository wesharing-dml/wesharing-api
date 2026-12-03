from __future__ import annotations

from typing import Any


DOMAIN_400_CODES = {
    "PMT_INVALID_STATUS",
    "PMT_INVALID_AMOUNT",
    "PMT_INVALID_CANCEL_AMOUNT",
    "PMT_AMOUNT_MISMATCH",
    "PMT_KEY_ALREADY_ASSIGNED",
}

PG_400_BAD_REQUEST_CODES = {
    "INVALID_REQUEST",
    "INVALID_UNREGISTERED_SUBMALL",
    "INVALID_REQUIRED_PARAM",
    "INVALID_API_KEY",
    "INVALID_REJECT_CARD",
    "INVALID_CARD_EXPIRATION",
    "INVALID_STOPPED_CARD",
    "INVALID_CARD_LOST_OR_STOLEN",
    "INVALID_CARD_NUMBER",
    "INVALID_CARD_INFO_RE_REGISTER",
    "INVALID_METADATA",
    "NOT_SUPPORTED_METHOD",
    "PAY_PROCESS_CANCELED",
    "EXCEED_MAX_CARD_INSTALLMENT_PLAN",
    "NOT_ALLOWED_POINT_USE",
    "INVALID_PASSWORD",
    "BELOW_MINIMUM_AMOUNT",
    "EXCEED_MAX_AMOUNT",
    "NOT_AVAILABLE_BANK",
    "ALREADY_PROCESSED_PAYMENT",
    "DUPLICATED_ORDER_ID",
    "REJECT_CARD_COMPANY",
    "REJECT_CARD_PAYMENT",
    "REJECT_ACCOUNT_PAYMENT",
    "REJECT_TOSSPAY_INVALID_ACCOUNT",
    "PAY_PROCESS_ABORTED",
    "FAILED_CARD_COMPANY",
    "ALREADY_CANCELED_PAYMENT",
    "CANCEL_AMOUNT_EXCEEDS_BALANCE",
    "CANCEL_STATUS_CHANGED",
    "NOT_CANCELABLE_PAYMENT",
    "NOT_CANCELABLE_AMOUNT",
    "SUSPECTED_PHISHING_PAYMENT",
    "RESTRICTED_TRANSFER_ACCOUNT",
}

PG_401_CODES = {
    "UNAUTHORIZED_KEY",
}

PG_403_CODES = {
    "FORBIDDEN_REQUEST",
    "FORBIDDEN_CONSECUTIVE_REQUEST",
}

PG_404_CODES = {
    "NOT_FOUND_PAYMENT",
    "NOT_FOUND_PAYMENT_SESSION",
    "PMT_NOT_FOUND",
}

PG_500_CODES = {
    "UNKNOWN_PAYMENT_ERROR",
    "FAILED_PAYMENT_INTERNAL_SYSTEM_PROCESSING",
    "FAILED_INTERNAL_SYSTEM_PROCESSING",
    "COMMON_ERROR",
    "PROVIDER_STATUS_UNHEALTHY",
    "FAILED_DB_PROCESSING",
}


def map_external_payment_error(status_code: int, body: Any) -> dict[str, Any]:
    """
    외부 결제사 오류를 우리 표준 에러 형식으로 매핑한다.
    반환값:
      {
        "http_status": int,
        "detail": {"code": "...", "content": "...", ...}
      }
    """
    payload = body if isinstance(body, dict) else {"raw": body}
    external_code = payload.get("code") if isinstance(payload.get("code"), str) else None
    external_message = payload.get("message") if isinstance(payload.get("message"), str) else "외부 결제 처리 중 오류가 발생했습니다."
    external_errors = payload.get("errors") if isinstance(payload.get("errors"), list) else None

    if status_code < 0:
        return {
            "http_status": 502,
            "detail": {
                "code": "EXTERNAL_PAYMENT_NETWORK_ERROR",
                "content": "외부 결제 시스템 호출에 실패했습니다.",
                "external_response_status": status_code,
                "external_response_body": payload,
            },
        }

    if external_code == "PMT_CONCURRENT_REQUEST":
        mapped_http = 409
    elif external_code in DOMAIN_400_CODES or external_code == "VALIDATION_ERROR" or external_code in PG_400_BAD_REQUEST_CODES:
        mapped_http = 400
    elif external_code in PG_401_CODES:
        mapped_http = 401
    elif external_code in PG_403_CODES:
        mapped_http = 403
    elif external_code in PG_404_CODES:
        mapped_http = 404
    elif external_code in PG_500_CODES:
        mapped_http = 500
    else:
        # 코드가 없거나 미등록 코드일 때는 외부 status를 우선 사용하되, 범위가 이상하면 500 처리
        mapped_http = status_code if status_code in {400, 401, 403, 404, 409, 500} else 500

    detail: dict[str, Any] = {
        "code": f"EXTERNAL_PAYMENT_{(external_code or 'UNKNOWN').upper()}",
        "content": external_message,
        "external_response_status": status_code,
        "external_response_body": payload,
    }
    if external_errors is not None:
        detail["external_errors"] = external_errors

    return {
        "http_status": mapped_http,
        "detail": detail,
    }
