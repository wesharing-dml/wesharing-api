from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from app.config.base_config import config
from app.models.users import User
from app.services.space_verification_ocr_service import _extract_text, _parse_date


RECOGNIZED_TALENT_DOCUMENTS = {
    "CERTIFICATE": {
        "label": "자격증",
        "keywords": ("자격증", "자격", "certification", "certificate", "license", "licence"),
    },
    "COMPLETION_CERTIFICATE": {
        "label": "수료증",
        "keywords": ("수료증", "수료", "이수증", "이수", "completion", "completed", "course"),
    },
    "DEGREE_CERTIFICATE": {
        "label": "학위증",
        "keywords": ("학위증", "학위", "졸업증명서", "졸업", "degree", "graduation", "diploma"),
    },
}

REQUIRED_FIELDS = ("document_type", "holder_name", "credential_name", "issuer_name", "issue_date")
SUPPORTED_DOCUMENT_TYPES = tuple(RECOGNIZED_TALENT_DOCUMENTS.keys())


def official_talent_ocr_policy() -> dict[str, Any]:
    return {
        "enabled": bool(config.TALENT_VERIFICATION_OCR_ENABLED),
        "google_vision_configured": bool(config.GOOGLE_VISION_API_KEY),
        "min_required_field_average_confidence": float(config.TALENT_VERIFICATION_OCR_MIN_CONFIDENCE),
        "supported_document_types": [
            {
                "document_type": key,
                "label": value["label"],
                "required_fields": list(REQUIRED_FIELDS),
            }
            for key, value in RECOGNIZED_TALENT_DOCUMENTS.items()
        ],
        "decision_policy": {
            "approved": "recognized document + exact applicant name + talent relevance + issuer + issue date + unexpired + avg confidence >= 0.80",
            "rejected": "document criteria fail after OCR succeeds; ambiguous documents may use relation-based verification",
            "technical_error": "OCR_RETRY_PENDING or OCR_FAILED; never documentary rejection",
            "max_attempts": 3, "retry_delays_seconds": [60, 300],
        },
        "pdf_text_parse_supported": True,
        "pdf_image_ocr_provider": "GOOGLE_VISION",
        "image_ocr_provider": "GOOGLE_VISION",
    }


async def review_official_talent_verification_documents(
    *,
    applicant: User | None,
    talent_name: str,
    talent_category: str | None,
    files: list[dict[str, Any]],
) -> dict[str, Any]:
    reviewed_at = datetime.utcnow().replace(microsecond=0).isoformat()
    if not config.TALENT_VERIFICATION_OCR_ENABLED:
        return _result(
            status="TECHNICAL_ERROR",
            reviewed_at=reviewed_at,
            reasons=["TALENT_VERIFICATION_OCR_DISABLED"],
            file_results=[],
        )

    file_results = []
    for file in files:
        result = await _review_single_file(applicant=applicant, talent_name=talent_name,
                                         talent_category=talent_category, file=file)
        file_results.append(result)
        # Inline-image 401/403 is a request-wide access problem, not a document
        # failure; more files with the same key cannot repair authorization.
        if (result.get("technical_error") or {}).get("code") == "OCR_ACCESS_DENIED":
            break

    if any(item["status"] == "APPROVED" for item in file_results):
        selected = next(item for item in file_results if item["status"] == "APPROVED")
        return _result(status="APPROVED", reviewed_at=reviewed_at, reasons=[], file_results=file_results, selected_file=selected)

    technical = next((item["technical_error"] for item in file_results if item.get("technical_error")), None)
    if technical:
        return {"status": "TECHNICAL_ERROR", "technical_error": technical}
    return _result(
        status="REJECTED",
        reviewed_at=reviewed_at,
        reasons=_unique_reasons(file_results),
        file_results=file_results,
        selected_file=file_results[0] if file_results else None,
    )


async def _review_single_file(
    *,
    applicant: User | None,
    talent_name: str,
    talent_category: str | None,
    file: dict[str, Any],
) -> dict[str, Any]:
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
        technical = text_result.get("technical_error")
        if not technical and text_result["status"] == "CONFIG_REQUIRED":
            technical = {"code": "OCR_CONFIGURATION_REQUIRED", "category": "CONFIGURATION", "retryable": False,
                         "http_status": None, "error_type": "Exception"}
        return {
            **base_payload,
            "status": "REJECTED",
            "extracted": {},
            "field_confidences": {},
            "checks": {},
            "technical_error": technical,
            "reasons": text_result["reasons"],
        }

    evaluation = _evaluate_text(
        text=text_result["text"],
        source_confidence=float(text_result["confidence"]),
        applicant=applicant,
        talent_name=talent_name,
        talent_category=talent_category,
    )
    return {**base_payload, **evaluation}


def _evaluate_text(
    *,
    text: str,
    source_confidence: float,
    applicant: User | None,
    talent_name: str,
    talent_category: str | None,
) -> dict[str, Any]:
    document_type = _detect_document_type(text)
    extracted = {
        "document_type": document_type,
        "holder_name": _extract_holder_name(text),
        "credential_name": _extract_credential_name(text, document_type),
        "issuer_name": _extract_issuer_name(text),
        "issue_date": _extract_issue_date(text),
        "expiry_date": _extract_expiry_date(text),
    }
    field_confidences = {
        field: source_confidence if extracted.get(field) else 0.0
        for field in (*REQUIRED_FIELDS, "expiry_date")
    }
    checks = _build_checks(
        extracted=extracted,
        field_confidences=field_confidences,
        applicant=applicant,
        talent_name=talent_name,
        talent_category=talent_category,
    )
    hard_reject_reasons = [
        key
        for key in ("file_visibility", "document_type_recognized", "holder_name_match", "expiry_date_valid")
        if not checks[key]["passed"] and checks[key].get("reject") is True
    ]
    soft_reasons = [key for key, value in checks.items() if not value["passed"] and key not in hard_reject_reasons]
    status = "APPROVED" if not hard_reject_reasons and not soft_reasons else "REJECTED"
    return {
        "status": status,
        "extracted": extracted,
        "field_confidences": field_confidences,
        "checks": checks,
        "reasons": hard_reject_reasons + soft_reasons,
    }


def _build_checks(
    *,
    extracted: dict[str, Any],
    field_confidences: dict[str, float],
    applicant: User | None,
    talent_name: str,
    talent_category: str | None,
) -> dict[str, dict[str, Any]]:
    min_confidence = float(config.TALENT_VERIFICATION_OCR_MIN_CONFIDENCE)
    required_confidences = [float(field_confidences.get(field, 0.0)) for field in REQUIRED_FIELDS]
    average_confidence = round(sum(required_confidences) / len(required_confidences), 4) if required_confidences else 0.0
    applicant_name = str(getattr(applicant, "real_name", None) or getattr(applicant, "nickname", None) or "").strip()
    holder_name = str(extracted.get("holder_name") or "").strip()
    exact_name_match = bool(applicant_name and holder_name and _normalize_name(applicant_name) == _normalize_name(holder_name))
    possible_name_match = bool(applicant_name and holder_name and _name_tokens_overlap(applicant_name, holder_name))
    relevance = _talent_relevance_check(str(extracted.get("credential_name") or ""), talent_name, talent_category)
    expiry = _expiry_date_check(str(extracted.get("expiry_date") or ""))
    missing_fields = [field for field in REQUIRED_FIELDS if not extracted.get(field)]
    return {
        "file_visibility": {
            "passed": bool(extracted.get("document_type") or extracted.get("credential_name") or extracted.get("issuer_name")),
            "reject": not bool(extracted.get("document_type") or extracted.get("credential_name") or extracted.get("issuer_name")),
            "rule": "document text must contain visible major information",
        },
        "document_type_recognized": {
            "passed": extracted.get("document_type") in SUPPORTED_DOCUMENT_TYPES,
            "reject": extracted.get("document_type") is None,
            "expected": list(SUPPORTED_DOCUMENT_TYPES),
            "actual": extracted.get("document_type"),
        },
        "required_fields_present": {
            "passed": not missing_fields,
            "reject": False,
            "required_fields": list(REQUIRED_FIELDS),
            "missing_fields": missing_fields,
        },
        "holder_name_match": {
            "passed": exact_name_match,
            "reject": bool(applicant_name and holder_name and not possible_name_match),
            "rule": "exact real-name match required for auto approval; partial/masked/romanized names require manual review",
            "applicant_name": applicant_name or None,
            "holder_name": holder_name or None,
            "possible_match": possible_name_match,
        },
        "talent_relevance": relevance,
        "issuer_name_present": {
            "passed": bool(extracted.get("issuer_name")),
            "reject": False,
            "issuer_name": extracted.get("issuer_name"),
        },
        "issue_date_present": {
            "passed": bool(extracted.get("issue_date")),
            "reject": False,
            "issue_date": extracted.get("issue_date"),
        },
        "expiry_date_valid": expiry,
        "required_field_average_confidence": {
            "passed": average_confidence >= min_confidence,
            "reject": False,
            "min_confidence": min_confidence,
            "average_confidence": average_confidence,
        },
    }


def _detect_document_type(text: str) -> str | None:
    normalized = _compact(text)
    for key, spec in RECOGNIZED_TALENT_DOCUMENTS.items():
        if any(_compact(keyword) in normalized for keyword in spec["keywords"]):
            return key
    return None


def _extract_holder_name(text: str) -> str | None:
    patterns = [
        r"(?:성[ \t]*)?명[ \t]*[:：]?[ \t]*([A-Za-z가-힣· ]{2,40})",
        r"(?:성명|이름|수여자|취득자|합격자|수료자|졸업자|name)[ \t]*[:：]?[ \t]*([A-Za-z가-힣· ]{2,40})",
        r"([가-힣]{2,5})[ \t]*(?:님은|은|는)[ \t]*(?:위[ \t]*)?(?:과정|교육|학위|자격)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return _clean_person_name(match.group(1))
    return None


def _extract_credential_name(text: str, document_type: str | None) -> str | None:
    label_patterns = [
        r"전[ \t\r\n]*공[ \t]*(?:\(?[ \t]*학[ \t]*위[ \t]*명[ \t]*\)?)?[ \t\r\n]*([^\n]{2,100})",
        r"(?:자격명|종목|과정명|교육과정|강좌명|전공|학위명|학과|credential|course|degree)\s*[:：]?\s*([^\n]{2,80})",
    ]
    for pattern in label_patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return _clean_value(match.group(1))

    if document_type == "DEGREE_CERTIFICATE":
        match = re.search(r"([^\n]{2,80}(?:학과|전공)[^\n]*(?:학사|석사|박사)[^\n]*)", text)
        if match:
            return _clean_value(match.group(1))
        match = re.search(r"([가-힣A-Za-z\s]{2,50}(?:학과|전공|학부|학사|석사|박사))", text)
        if match:
            return _clean_value(match.group(1))
    if document_type == "CERTIFICATE":
        match = re.search(r"([가-힣A-Za-z0-9\s]{2,60}(?:자격증|자격|기사|기능사|산업기사|전문가|지도사))", text)
        if match:
            return _clean_value(match.group(1))
    if document_type == "COMPLETION_CERTIFICATE":
        match = re.search(r"([가-힣A-Za-z0-9\s]{2,80}(?:과정|교육|강의|워크숍|부트캠프))", text)
        if match:
            return _clean_value(match.group(1))
    return None


def _extract_issuer_name(text: str) -> str | None:
    patterns = [
        r"(?:발급기관|발행기관|교육기관|학교명|기관명|issuer|issued by)\s*[:：]?\s*([^\n]{2,80})",
        r"([가-힣A-Za-z0-9\s]{2,60}(?:대학교|대학|학교|협회|공단|원장|기관|아카데미|센터|교육원|부트캠프))",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return _clean_value(match.group(1))
    return None


def _extract_issue_date(text: str) -> str | None:
    patterns = [
        r"위의\s*사실을\s*증명함[.\s]*([0-9]{4}[년.\-/]\s*[0-9]{1,2}[월.\-/]\s*[0-9]{1,2})",
        r"(?:발급일|발행일|수료일|졸업일|취득일|합격일|issued on|date)\s*[:：]?\s*([0-9년월일.\-/\s]{8,20})",
        r"([0-9]{4}[.\-/년]\s*[0-9]{1,2}[.\-/월]\s*[0-9]{1,2})",
    ]
    for pattern in patterns:
        parsed = _first_date(pattern, text)
        if parsed:
            return parsed.isoformat()
    return None


def _extract_expiry_date(text: str) -> str | None:
    patterns = [
        r"(?:유효기간|만료일|expiry|expires|valid until)\s*[:：]?\s*([0-9년월일.\-/\s]{8,20})",
        r"(?:까지|to)\s*([0-9]{4}[.\-/년]\s*[0-9]{1,2}[.\-/월]\s*[0-9]{1,2})",
    ]
    dates: list[date] = []
    for pattern in patterns:
        parsed = _first_date(pattern, text)
        if parsed:
            dates.append(parsed)
    return max(dates).isoformat() if dates else None


def _first_date(pattern: str, text: str) -> date | None:
    match = re.search(pattern, text, flags=re.IGNORECASE)
    if not match:
        return None
    return _parse_date(match.group(1))


def _expiry_date_check(value: str) -> dict[str, Any]:
    if not value:
        return {
            "passed": True,
            "reject": False,
            "rule": "expiry_date optional; if present, must be >= review_date",
            "actual": None,
            "review_date": date.today().isoformat(),
        }
    parsed = _parse_date(value)
    today = date.today()
    return {
        "passed": parsed is not None and parsed >= today,
        "reject": parsed is not None and parsed < today,
        "rule": "expiry_date >= review_date",
        "actual": parsed.isoformat() if parsed else value,
        "review_date": today.isoformat(),
    }


def _talent_relevance_check(credential_name: str, talent_name: str, talent_category: str | None) -> dict[str, Any]:
    credential_key = _compact(credential_name)
    talent_key = _compact(talent_name)
    category_key = _compact(talent_category or "")
    matched_terms: list[str] = []
    if credential_key and talent_key and (talent_key in credential_key or credential_key in talent_key):
        matched_terms.append(talent_name)

    category_terms = _category_terms(talent_category)
    for term in category_terms:
        if _compact(term) and _compact(term) in credential_key:
            matched_terms.append(term)

    return {
        "passed": bool(matched_terms),
        "reject": False,
        "rule": "credential_name must match talent_name or category keyword for auto approval",
        "credential_name": credential_name or None,
        "talent_name": talent_name,
        "talent_category": talent_category,
        "matched_terms": sorted(set(matched_terms)),
        "category_key": category_key or None,
    }


def _category_terms(talent_category: str | None) -> list[str]:
    raw = str(talent_category or "")
    terms = [raw]
    key = raw.upper()
    if key == "DIGITAL_IT" or any(token in raw for token in ("디지털", "IT", "소프트웨어")):
        terms += ["디지털", "IT", "소프트웨어", "컴퓨터", "프로그래밍", "포토샵", "디자인"]
    elif key == "TECH_REPAIR" or any(token in raw for token in ("기술", "수리")):
        terms += ["기술", "수리", "정비", "기사", "기능사"]
    elif key == "CARE_COUNSELING" or any(token in raw for token in ("상담", "케어")):
        terms += ["상담", "심리", "복지", "케어"]
    elif key == "EDU_ART" or any(token in raw for token in ("교육", "학습", "예술")):
        terms += ["교육", "강의", "교사", "예술", "미술", "음악"]
    return terms


def _normalize_name(value: str) -> str:
    return re.sub(r"[\s·.\-_*]", "", value or "").lower()


def _name_tokens_overlap(left: str, right: str) -> bool:
    left_key = _normalize_name(left)
    right_key = _normalize_name(right)
    if not left_key or not right_key:
        return False
    if "*" in left or "*" in right:
        return False
    return left_key in right_key or right_key in left_key


def _compact(value: str) -> str:
    return re.sub(r"[\s,()（）\[\]\-_/]", "", value or "").lower()


def _clean_person_name(value: str) -> str:
    cleaned = re.sub(r"\s+", " ", value).strip(" :：\t\r\n")
    cleaned = re.split(r"(?:생년|주민|자격|과정|학위|전공|발급|수료|졸업)", cleaned)[0].strip()
    return cleaned or value.strip()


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
        "policy": official_talent_ocr_policy(),
        "reasons": reasons,
        "selected_file": selected_file,
        "file_results": file_results,
    }
