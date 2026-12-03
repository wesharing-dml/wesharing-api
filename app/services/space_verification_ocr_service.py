from __future__ import annotations

import base64
import json
import re
from datetime import date, datetime
from io import BytesIO
from typing import Any

import fitz
import httpx
from pypdf import PdfReader

from app.config.base_config import config
from app.models.spaces import Space
from app.services.request_diagnostics import logger as diagnostic_logger


RECOGNIZED_DOCUMENTS = {
    "REGISTRY_CERTIFICATE": {
        "label": "등기사항전부증명서",
        "keywords": ("등기사항전부증명서", "등기부등본", "등기사항증명서"),
        "required_fields": ("document_type", "document_address", "issue_date"),
    },
    "BUSINESS_REGISTRATION": {
        "label": "사업자등록증 또는 사업자등록증명",
        "keywords": ("사업자등록증", "사업자등록증명", "사업자등록증명원"),
        "required_fields": ("document_type", "document_address"),
    },
    "LEASE_AGREEMENT": {
        "label": "임대차계약서",
        "keywords": ("임대차계약서", "부동산임대차", "임대차 계약"),
        "required_fields": ("document_type", "document_address", "valid_to"),
    },
}

IMAGE_CONTENT_TYPES = {"image/jpeg", "image/jpg", "image/png"}
PDF_CONTENT_TYPE = "application/pdf"
PDF_OCR_MAX_PAGES = 3
PDF_OCR_ZOOM = 2.0


def official_ocr_policy() -> dict[str, Any]:
    return {
        "enabled": bool(config.SPACE_VERIFICATION_OCR_ENABLED),
        "google_vision_configured": bool(config.GOOGLE_VISION_API_KEY),
        "min_confidence": float(config.SPACE_VERIFICATION_OCR_MIN_CONFIDENCE),
        "issue_max_age_days": int(config.SPACE_VERIFICATION_OCR_ISSUE_MAX_AGE_DAYS),
        "supported_document_types": [
            {
                "document_type": key,
                "label": value["label"],
                "required_fields": list(value["required_fields"]),
            }
            for key, value in RECOGNIZED_DOCUMENTS.items()
        ],
        "pdf_text_parse_supported": True,
        "pdf_image_ocr_provider": "GOOGLE_VISION",
        "image_ocr_provider": "GOOGLE_VISION",
    }


async def review_official_space_verification_documents(
    *,
    space: Space,
    files: list[dict[str, Any]],
) -> dict[str, Any]:
    reviewed_at = datetime.utcnow().replace(microsecond=0).isoformat()
    if not config.SPACE_VERIFICATION_OCR_ENABLED:
        return _result(
            status="CONFIG_REQUIRED",
            reviewed_at=reviewed_at,
            reasons=["SPACE_VERIFICATION_OCR_DISABLED"],
            file_results=[],
        )

    file_results: list[dict[str, Any]] = []
    for file in files:
        file_results.append(await _review_single_file(space=space, file=file))

    if any(item["status"] == "APPROVED" for item in file_results):
        selected = next(item for item in file_results if item["status"] == "APPROVED")
        return _result(status="APPROVED", reviewed_at=reviewed_at, reasons=[], file_results=file_results, selected_file=selected)

    config_required = [item for item in file_results if item["status"] == "CONFIG_REQUIRED"]
    if config_required:
        return _result(
            status="CONFIG_REQUIRED",
            reviewed_at=reviewed_at,
            reasons=_unique_reasons(file_results),
            file_results=file_results,
            selected_file=config_required[0],
        )

    return _result(
        status="REJECTED",
        reviewed_at=reviewed_at,
        reasons=_unique_reasons(file_results),
        file_results=file_results,
        selected_file=file_results[0] if file_results else None,
    )


async def _review_single_file(*, space: Space, file: dict[str, Any]) -> dict[str, Any]:
    body = file.get("body") or b""
    content_type = str(file.get("content_type") or "").lower()
    filename = str(file.get("filename") or file.get("key") or "")

    text_result = await _extract_text(file_body=body, content_type=content_type)
    base_payload = {
        "filename": filename,
        "content_type": content_type,
        "key": file.get("key"),
        "source": text_result["source"],
        "ocr_confidence": text_result["confidence"],
    }
    if text_result["status"] != "OK":
        return {
            **base_payload,
            "status": text_result["status"],
            "extracted": {},
            "field_confidences": {},
            "checks": {},
            "reasons": text_result["reasons"],
        }

    evaluation = _evaluate_text(
        text=text_result["text"],
        source_confidence=float(text_result["confidence"]),
        registered_address=str(space.address or ""),
    )
    return {**base_payload, **evaluation}


async def _extract_text(*, file_body: bytes, content_type: str) -> dict[str, Any]:
    if content_type == PDF_CONTENT_TYPE:
        text = _extract_pdf_text(file_body)
        if text.strip():
            return {"status": "OK", "source": "PDF_TEXT", "text": text, "confidence": 1.0, "reasons": []}
        if not config.GOOGLE_VISION_API_KEY:
            return {
                "status": "CONFIG_REQUIRED",
                "source": "PDF_TEXT",
                "text": "",
                "confidence": 0.0,
                "reasons": ["PDF_TEXT_NOT_EXTRACTABLE_DOCUMENT_OCR_REQUIRED", "GOOGLE_VISION_API_KEY_REQUIRED"],
            }
        return await _extract_pdf_image_text_with_google_vision(file_body)

    if content_type in IMAGE_CONTENT_TYPES:
        if not config.GOOGLE_VISION_API_KEY:
            return {
                "status": "CONFIG_REQUIRED",
                "source": "GOOGLE_VISION",
                "text": "",
                "confidence": 0.0,
                "reasons": ["GOOGLE_VISION_API_KEY_REQUIRED"],
            }
        return await _extract_image_text_with_google_vision(file_body)

    return {"status": "REJECTED", "source": "UNSUPPORTED", "text": "", "confidence": 0.0, "reasons": ["UNSUPPORTED_FILE_TYPE"]}


def _extract_pdf_text(file_body: bytes) -> str:
    try:
        reader = PdfReader(BytesIO(file_body))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception:
        return ""


async def _extract_pdf_image_text_with_google_vision(file_body: bytes) -> dict[str, Any]:
    try:
        rendered_pages = _render_pdf_pages_to_png(file_body, max_pages=PDF_OCR_MAX_PAGES)
    except Exception as exc:
        return {
            "status": "CONFIG_REQUIRED",
            "source": "PDF_GOOGLE_VISION",
            "text": "",
            "confidence": 0.0,
            "reasons": [f"PDF_RENDER_FAILED:{exc.__class__.__name__}"],
        }

    if not rendered_pages:
        return {
            "status": "CONFIG_REQUIRED",
            "source": "PDF_GOOGLE_VISION",
            "text": "",
            "confidence": 0.0,
            "reasons": ["PDF_TEXT_NOT_EXTRACTABLE_DOCUMENT_OCR_REQUIRED"],
        }

    page_results = []
    for page in rendered_pages:
        result = await _extract_image_text_with_google_vision(page)
        page_results.append(result)
        if (result.get("technical_error") or {}).get("code") == "OCR_ACCESS_DENIED":
            break
    usable_results = [result for result in page_results if result["status"] == "OK" and str(result.get("text") or "").strip()]
    if usable_results:
        text = "\n".join(str(result.get("text") or "") for result in usable_results)
        confidence = round(sum(float(result.get("confidence") or 0.0) for result in usable_results) / len(usable_results), 4)
        return {
            "status": "OK",
            "source": "PDF_GOOGLE_VISION",
            "text": text,
            "confidence": confidence,
            "reasons": [],
        }

    return {
        "status": "CONFIG_REQUIRED" if any(result["status"] == "CONFIG_REQUIRED" for result in page_results) else "REJECTED",
        "source": "PDF_GOOGLE_VISION",
        "text": "",
        "confidence": 0.0,
        "reasons": _unique_reason_values(page_results) or ["PDF_TEXT_NOT_EXTRACTABLE_DOCUMENT_OCR_REQUIRED"],
        "technical_error": next((r["technical_error"] for r in page_results if r.get("technical_error")), None),
    }


def _render_pdf_pages_to_png(file_body: bytes, *, max_pages: int) -> list[bytes]:
    rendered_pages: list[bytes] = []
    with fitz.open(stream=file_body, filetype="pdf") as document:
        matrix = fitz.Matrix(PDF_OCR_ZOOM, PDF_OCR_ZOOM)
        for page_index in range(min(len(document), max_pages)):
            page = document.load_page(page_index)
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            rendered_pages.append(pixmap.tobytes("png"))
    return rendered_pages


# Fixed provider reasons only. Never retain Google messages, metadata, URLs or keys.
_SAFE_VISION_REASONS = frozenset({
    "API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_SERVICE_BLOCKED",
    "API_KEY_IP_ADDRESS_BLOCKED", "API_KEY_HTTP_REFERRER_BLOCKED",
    "API_KEY_ANDROID_APP_BLOCKED", "API_KEY_IOS_APP_BLOCKED",
    "SERVICE_DISABLED", "BILLING_DISABLED", "CONSUMER_INVALID",
    "ACCESS_TOKEN_SCOPE_INSUFFICIENT", "IAM_PERMISSION_DENIED",
    "RATE_LIMIT_EXCEEDED", "QUOTA_EXCEEDED",
})


def _safe_vision_error_reason(response) -> str | None:
    try:
        error = response.json().get("error", {})
        details = error.get("details", []) if isinstance(error, dict) else []
        for detail in details if isinstance(details, list) else []:
            if not isinstance(detail, dict) or detail.get("@type") != "type.googleapis.com/google.rpc.ErrorInfo":
                continue
            reason = detail.get("reason")
            if isinstance(reason, str) and reason in _SAFE_VISION_REASONS:
                return reason
    except (ValueError, TypeError, AttributeError):
        pass
    return None


async def _extract_image_text_with_google_vision(file_body: bytes) -> dict[str, Any]:
    payload = {
        "requests": [
            {
                "image": {"content": base64.b64encode(file_body).decode("ascii")},
                "features": [{"type": "DOCUMENT_TEXT_DETECTION"}],
            }
        ]
    }
    try:
        async with httpx.AsyncClient(timeout=float(config.GOOGLE_VISION_TIMEOUT_SEC)) as client:
            response = await client.post(
                str(config.GOOGLE_VISION_API_URL),
                params={"key": config.GOOGLE_VISION_API_KEY},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
    except Exception as exc:
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        error_type = "HTTPStatusError" if isinstance(exc, httpx.HTTPStatusError) else (
            "TimeoutException" if isinstance(exc, httpx.TimeoutException) else (
                "RequestError" if isinstance(exc, httpx.RequestError) else "Exception"
            )
        )
        diagnostic = {
            "event": "ocr_error", "provider": "GOOGLE_VISION",
            "http_status": status if type(status) is int and 100 <= status <= 599 else None,
            "error_type": error_type,
        }
        reason = _safe_vision_error_reason(exc.response) if isinstance(exc, httpx.HTTPStatusError) else None
        if reason is not None:
            diagnostic["provider_reason"] = reason
        diagnostic_logger.error(json.dumps(diagnostic))
        return {
            "status": "CONFIG_REQUIRED",
            "source": "GOOGLE_VISION",
            "text": "",
            "confidence": 0.0,
            "reasons": [f"GOOGLE_VISION_REQUEST_FAILED:{error_type}"],
            "technical_error": vision_technical_error(status, error_type),
        }

    result = (data.get("responses") or [{}])[0]
    if result.get("error"):
        return {
            "status": "CONFIG_REQUIRED",
            "source": "GOOGLE_VISION",
            "text": "",
            "confidence": 0.0,
            "reasons": ["GOOGLE_VISION_ERROR"],
            "technical_error": vision_technical_error({3: 400, 7: 403, 8: 429, 13: 500, 14: 503, 16: 401}.get(result["error"].get("code")), "GoogleResponseError"),
        }
    annotation = result.get("fullTextAnnotation") or {}
    text = str(annotation.get("text") or "")
    confidence = _average_google_vision_confidence(annotation)
    return {"status": "OK", "source": "GOOGLE_VISION", "text": text, "confidence": confidence, "reasons": []}


def _average_google_vision_confidence(annotation: dict[str, Any]) -> float:
    values: list[float] = []
    for page in annotation.get("pages") or []:
        for block in page.get("blocks") or []:
            if block.get("confidence") is not None:
                values.append(float(block["confidence"]))
    if not values:
        return 1.0 if annotation.get("text") else 0.0
    return round(sum(values) / len(values), 4)


def _unique_reason_values(results: list[dict[str, Any]]) -> list[str]:
    values: list[str] = []
    for result in results:
        for reason in result.get("reasons") or []:
            if reason not in values:
                values.append(str(reason))
    return values


def _evaluate_text(*, text: str, source_confidence: float, registered_address: str) -> dict[str, Any]:
    document_type = _detect_document_type(text)
    extracted = {
        "document_type": document_type,
        "document_address": _extract_document_address(text),
        "issue_date": _extract_issue_date(text, document_type),
        "valid_to": _extract_valid_to(text, document_type),
    }
    field_confidences = {
        field: source_confidence if extracted.get(field) else 0.0 for field in ("document_type", "document_address", "issue_date", "valid_to")
    }
    checks = _build_checks(
        document_type=document_type,
        extracted=extracted,
        field_confidences=field_confidences,
        registered_address=registered_address,
    )
    reasons = [key for key, value in checks.items() if not value["passed"]]
    status = "APPROVED" if not reasons else "REJECTED"
    return {
        "status": status,
        "extracted": extracted,
        "field_confidences": field_confidences,
        "checks": checks,
        "reasons": reasons,
    }


def _detect_document_type(text: str) -> str | None:
    normalized = _compact(text)
    for key, spec in RECOGNIZED_DOCUMENTS.items():
        if any(_compact(keyword) in normalized for keyword in spec["keywords"]):
            return key
    return None


def _extract_document_address(text: str) -> str | None:
    label_patterns = [
        r"(?:소재지|사업장\s*주소|임대\s*목적물\s*주소|목적물\s*소재지|부동산의\s*표시)\s*[:：]?\s*([^\n]{8,120})",
    ]
    for pattern in label_patterns:
        match = re.search(pattern, text)
        if match:
            return _clean_value(match.group(1))

    address_pattern = r"((?:서울|인천|부산|대구|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주)[^\n]{0,80}?(?:로|길)\s*\d+(?:-\d+)?)"
    match = re.search(address_pattern, text)
    if match:
        return _clean_value(match.group(1))
    return None


def _extract_issue_date(text: str, document_type: str | None) -> str | None:
    if document_type == "LEASE_AGREEMENT":
        return None
    patterns = [r"(?:발급일|발행일|교부일|증명일)\s*[:：]?\s*([0-9년월일.\-/\s]{8,20})"]
    if document_type != "BUSINESS_REGISTRATION":
        patterns.append(r"([0-9]{4}[.\-/년]\s*[0-9]{1,2}[.\-/월]\s*[0-9]{1,2})")
    for pattern in patterns:
        value = _first_date(pattern, text)
        if value:
            return value.isoformat()
    return None


def _extract_valid_to(text: str, document_type: str | None) -> str | None:
    if document_type != "LEASE_AGREEMENT":
        return None
    dates = _all_dates(text)
    if not dates:
        return None
    return max(dates).isoformat()


def _build_checks(
    *,
    document_type: str | None,
    extracted: dict[str, Any],
    field_confidences: dict[str, float],
    registered_address: str,
) -> dict[str, dict[str, Any]]:
    min_confidence = float(config.SPACE_VERIFICATION_OCR_MIN_CONFIDENCE)
    required_fields = tuple(RECOGNIZED_DOCUMENTS.get(document_type or "", {}).get("required_fields") or ())
    confidence_failures = [field for field in required_fields if field_confidences.get(field, 0.0) < min_confidence]
    address_match = _address_matches(str(extracted.get("document_address") or ""), registered_address)
    date_check = _date_check(document_type, extracted)
    return {
        "document_type_recognized": {
            "passed": document_type in RECOGNIZED_DOCUMENTS,
            "expected": list(RECOGNIZED_DOCUMENTS.keys()),
            "actual": document_type,
        },
        "required_fields_present": {
            "passed": all(extracted.get(field) for field in required_fields),
            "required_fields": list(required_fields),
            "missing_fields": [field for field in required_fields if not extracted.get(field)],
        },
        "field_confidence": {
            "passed": not confidence_failures,
            "min_confidence": min_confidence,
            "failed_fields": confidence_failures,
        },
        "address_match": address_match,
        "date_valid": date_check,
    }


def _date_check(document_type: str | None, extracted: dict[str, Any]) -> dict[str, Any]:
    today = date.today()
    if document_type == "REGISTRY_CERTIFICATE":
        issue_date = _parse_date(str(extracted.get("issue_date") or ""))
        max_days = int(config.SPACE_VERIFICATION_OCR_ISSUE_MAX_AGE_DAYS)
        passed = issue_date is not None and 0 <= (today - issue_date).days <= max_days
        return {
            "passed": passed,
            "rule": f"issue_date within {max_days} days",
            "actual": issue_date.isoformat() if issue_date else None,
            "review_date": today.isoformat(),
        }
    if document_type == "BUSINESS_REGISTRATION":
        issue_date = _parse_date(str(extracted.get("issue_date") or ""))
        max_days = int(config.SPACE_VERIFICATION_OCR_ISSUE_MAX_AGE_DAYS)
        passed = issue_date is None or 0 <= (today - issue_date).days <= max_days
        return {
            "passed": passed,
            "rule": f"issue_date optional; if present, within {max_days} days",
            "actual": issue_date.isoformat() if issue_date else None,
            "review_date": today.isoformat(),
        }
    if document_type == "LEASE_AGREEMENT":
        valid_to = _parse_date(str(extracted.get("valid_to") or ""))
        return {
            "passed": valid_to is not None and valid_to >= today,
            "rule": "valid_to >= review_date",
            "actual": valid_to.isoformat() if valid_to else None,
            "review_date": today.isoformat(),
        }
    return {"passed": False, "rule": "recognized document date rule required", "actual": None, "review_date": today.isoformat()}


def _address_matches(document_address: str, registered_address: str) -> dict[str, Any]:
    doc = _address_parts(document_address)
    registered = _address_parts(registered_address)
    matched = {
        "sigungu": bool(doc["sigungu"] and doc["sigungu"] == registered["sigungu"]),
        "road_name": bool(doc["road_name"] and doc["road_name"] == registered["road_name"]),
        "building_no": bool(doc["building_no"] and doc["building_no"] == registered["building_no"]),
    }
    return {
        "passed": all(matched.values()),
        "matched": matched,
        "document_address_parts": doc,
        "registered_address_parts": registered,
    }


def _address_parts(address: str) -> dict[str, str | None]:
    compact = _compact(address)
    without_province = re.sub(
        r"^(서울특별시|서울시|서울|인천광역시|인천시|인천|부산광역시|부산시|부산|대구광역시|대구시|대구|광주광역시|광주시|광주|대전광역시|대전시|대전|울산광역시|울산시|울산|세종특별자치시|세종시|세종|경기도|경기|강원특별자치도|강원도|강원|충청북도|충북|충청남도|충남|전북특별자치도|전라북도|전북|전라남도|전남|경상북도|경북|경상남도|경남|제주특별자치도|제주도|제주)",
        "",
        compact,
    )
    sigungu_match = re.match(r"([가-힣]+(?:시|군|구))", without_province)
    road_source = without_province[sigungu_match.end() :] if sigungu_match else compact
    road_match = re.search(r"([가-힣0-9]+(?:로|길))(\d+(?:-\d+)?)", road_source)
    return {
        "sigungu": sigungu_match.group(1) if sigungu_match else None,
        "road_name": road_match.group(1) if road_match else None,
        "building_no": road_match.group(2) if road_match else None,
    }


def _first_date(pattern: str, text: str) -> date | None:
    match = re.search(pattern, text)
    if not match:
        return None
    return _parse_date(match.group(1))


def _all_dates(text: str) -> list[date]:
    pattern = r"([0-9]{4}[.\-/년]\s*[0-9]{1,2}[.\-/월]\s*[0-9]{1,2})"
    dates = [_parse_date(match.group(1)) for match in re.finditer(pattern, text)]
    return [value for value in dates if value is not None]


def _parse_date(value: str) -> date | None:
    match = re.search(r"([0-9]{4})\s*[.\-/년]\s*([0-9]{1,2})\s*[.\-/월]\s*([0-9]{1,2})", value)
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _compact(value: str) -> str:
    return re.sub(r"[\s,()（）\[\]\-]", "", value or "")


def _clean_value(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip(" :：\t\r\n")


def _unique_reasons(file_results: list[dict[str, Any]]) -> list[str]:
    reasons: list[str] = []
    for item in file_results:
        for reason in item.get("reasons") or []:
            if reason not in reasons:
                reasons.append(reason)
    return reasons


def _result(
    *,
    status: str,
    reviewed_at: str,
    reasons: list[str],
    file_results: list[dict[str, Any]],
    selected_file: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "reviewed_at": reviewed_at,
        "policy": official_ocr_policy(),
        "reasons": reasons,
        "selected_file": selected_file,
        "file_results": file_results,
    }


def vision_technical_error(status: int | None, error_type: str) -> dict[str, Any]:
    """Bounded classification only; never retain response messages or request data."""
    if status in {401, 403}:
        category, code, retryable = "CONFIGURATION", "OCR_ACCESS_DENIED", False
    elif status is not None and 300 <= status < 500 and status not in {408, 429}:
        category, code, retryable = "REQUEST", "OCR_REQUEST_INVALID", False
    elif status == 429:
        category, code, retryable = "RATE_LIMIT", "OCR_RATE_LIMIT", True
    else:
        category, code, retryable = "UPSTREAM", "OCR_UPSTREAM_UNAVAILABLE", True
    return {"code": code, "category": category, "retryable": retryable,
            "http_status": status if type(status) is int and 100 <= status <= 599 else None,
            "error_type": error_type if error_type in {"HTTPStatusError", "TimeoutException", "RequestError", "GoogleResponseError", "Exception"} else "Exception"}
