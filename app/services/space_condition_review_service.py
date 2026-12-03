"""Post-use image condition review integration for space providers."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services import api_and_d_client

_OVERALL_RESULTS = {"GOOD", "CHECK_REQUIRED", "UNDETERMINED"}
_SUITABILITY_RESULTS = {"SUITABLE", "PARTIALLY_SUITABLE", "UNSUITABLE"}
_CONDITION_RESULTS = {"NO_ISSUE", "ISSUE_DETECTED", "UNDETERMINED"}


def _string(value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return None
    text = str(value).strip()
    return text or None


def _localized_text(value: Any) -> dict[str, str] | None:
    """Normalize APIND's bilingual response and legacy string responses.

    APIND now returns every displayable condition-review sentence as
    ``{"ko": "...", "en": "..."}``. A legacy single string is deliberately
    duplicated while APIND's staged rollout completes, so DML's API has one
    stable shape for FE and persisted historical checkout records.
    """
    if isinstance(value, dict):
        ko = _string(value.get("ko"))
        en = _string(value.get("en"))
        if not ko and not en:
            return None
        return {"ko": ko or en or "", "en": en or ko or ""}

    text = _string(value)
    if text is None:
        return None
    return {"ko": text, "en": text}


def _localized_text_list(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    return [text for item in value if (text := _localized_text(item))]


def _enum(value: Any, allowed: set[str]) -> str | None:
    normalized = str(value or "").strip().upper()
    return normalized if normalized in allowed else None


def _condition_result(value: Any) -> dict[str, Any]:
    source = value if isinstance(value, dict) else {}
    return {
        "status": _enum(source.get("status"), _CONDITION_RESULTS) or "UNDETERMINED",
        "description": _localized_text(source.get("description")),
    }


def _failed_review(*, error_code: str, error_message_ko: str, error_message_en: str) -> dict[str, Any]:
    return {
        "status": "FAILED",
        "error_code": error_code,
        "error_message": {"ko": error_message_ko, "en": error_message_en},
        "analyzed_at": datetime.utcnow().isoformat(),
    }


def normalize_space_condition_review(payload: Any) -> dict[str, Any]:
    """Return the stable DML contract for a successful APIND response."""
    if not isinstance(payload, dict):
        return _failed_review(
            error_code="APIND_SPACE_CONDITION_REVIEW_INVALID_RESPONSE",
            error_message_ko="AI 이미지 분석 응답을 확인할 수 없습니다. 공간 제공자가 직접 검토할 수 있습니다.",
            error_message_en="The AI image analysis response is unavailable. The space provider can review it manually.",
        )

    overall_result = _enum(payload.get("overall_result"), _OVERALL_RESULTS)
    image_suitability = payload.get("image_suitability")
    condition_results = payload.get("condition_results")
    if overall_result is None or not isinstance(image_suitability, dict) or not isinstance(condition_results, dict):
        return _failed_review(
            error_code="APIND_SPACE_CONDITION_REVIEW_INVALID_RESPONSE",
            error_message_ko="AI 이미지 분석 응답이 완전하지 않습니다. 공간 제공자가 직접 검토할 수 있습니다.",
            error_message_en="The AI image analysis response is incomplete. The space provider can review it manually.",
        )

    suitability_status = _enum(image_suitability.get("status"), _SUITABILITY_RESULTS) or "UNSUITABLE"
    raw_findings = payload.get("image_findings") if isinstance(payload.get("image_findings"), list) else []
    image_findings: list[dict[str, Any]] = []
    for item in raw_findings:
        if not isinstance(item, dict):
            continue
        try:
            image_index = int(item.get("image_index"))
        except (TypeError, ValueError):
            continue
        image_findings.append(
            {
                "image_index": image_index,
                "image_url": _string(item.get("image_url")),
                "suitability": _enum(item.get("suitability"), _SUITABILITY_RESULTS) or "UNSUITABLE",
                "issues": _localized_text_list(item.get("issues")),
                "findings": _localized_text_list(item.get("findings")),
            }
        )

    return {
        "status": "COMPLETED",
        "overall_result": overall_result,
        "summary": _localized_text(payload.get("summary")),
        "image_suitability": {
            "status": suitability_status,
            "analyzable": bool(image_suitability.get("analyzable", False)),
            "quality_issues": _localized_text_list(image_suitability.get("quality_issues")),
            "coverage_issues": _localized_text_list(image_suitability.get("coverage_issues")),
        },
        "condition_results": {
            "organization": _condition_result(condition_results.get("organization")),
            "cleanliness": _condition_result(condition_results.get("cleanliness")),
            "left_items": _condition_result(condition_results.get("left_items")),
            "damage_suspected": _condition_result(condition_results.get("damage_suspected")),
        },
        "image_findings": image_findings,
        "provider_check_items": _localized_text_list(payload.get("provider_check_items")),
        "conflicting_findings": bool(payload.get("conflicting_findings", False)),
        "analyzed_at": datetime.utcnow().isoformat(),
    }


def normalize_persisted_space_condition_review(payload: Any) -> dict[str, Any]:
    """Return the current API shape for checkout results saved before/after APIND v2."""
    if not isinstance(payload, dict):
        return {"status": "NOT_REQUESTED"}

    status = _enum(payload.get("status"), {"NOT_REQUESTED", "COMPLETED", "FAILED"})
    if status == "NOT_REQUESTED":
        return {"status": "NOT_REQUESTED"}
    if status == "FAILED":
        message = _localized_text(payload.get("error_message"))
        return {
            "status": "FAILED",
            "error_code": _string(payload.get("error_code")) or "APIND_SPACE_CONDITION_REVIEW_FAILED",
            "error_message": message
            or {
                "ko": "AI 이미지 분석에 실패했습니다. 공간 제공자가 직접 검토할 수 있습니다.",
                "en": "AI image analysis failed. The space provider can review it manually.",
            },
            "analyzed_at": payload.get("analyzed_at"),
        }
    if status == "COMPLETED" or "overall_result" in payload:
        return normalize_space_condition_review(payload)
    return _failed_review(
        error_code="SPACE_CONDITION_REVIEW_PERSISTED_DATA_INVALID",
        error_message_ko="AI 이미지 검토 결과를 확인할 수 없습니다. 공간 제공자가 직접 검토할 수 있습니다.",
        error_message_en="The AI image review result is unavailable. The space provider can review it manually.",
    )


async def analyze_space_condition_images(image_urls: list[str]) -> dict[str, Any]:
    """Call APIND, but do not let an AI failure block manual provider review."""
    try:
        status_code, body = await api_and_d_client.review_space_condition_images(image_urls)
    except Exception:
        return _failed_review(
            error_code="APIND_SPACE_CONDITION_REVIEW_REQUEST_FAILED",
            error_message_ko="AI 이미지 분석 요청에 실패했습니다. 공간 제공자가 직접 검토할 수 있습니다.",
            error_message_en="The AI image analysis request failed. The space provider can review it manually.",
        )
    if status_code == 200:
        return normalize_space_condition_review(body)

    detail = body if isinstance(body, dict) else {}
    error_code = _string(detail.get("code") or detail.get("error")) or "APIND_SPACE_CONDITION_REVIEW_FAILED"
    return _failed_review(
        error_code=error_code,
        error_message_ko="AI 이미지 분석에 실패했습니다. 공간 제공자가 직접 검토할 수 있습니다.",
        error_message_en="AI image analysis failed. The space provider can review it manually.",
    )
