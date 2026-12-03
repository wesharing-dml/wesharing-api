from __future__ import annotations

import re
import json
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional

from app.i18n.messages import normalize_locale
from app.services.space_calendar_service import as_utc_naive, is_closed_holiday, schedule_availability_code, space_zone
from app.utils.display_labels import display_rule_value

OUTCOME_REVIEW_REASON = "공간 활동 목표와 모임 설명의 표현이 달라 문구 비교만으로 정합성을 확정할 수 없습니다. 활동 목적의 관련성을 확인해 주세요."
LEGACY_OUTCOME_FAIL_REASON = "활동 목표와 공간 아웃컴 정합성이 낮아 추가 숙의 검토가 필요합니다."

POLICY_CHECK_DETAIL_LABELS: dict[str, tuple[str, str]] = {
    "max_capacity": ("최대 수용 인원", "Maximum capacity"),
    "min_capacity": ("최소 이용 인원", "Minimum participants"),
    "expected_participants": ("예상 참여 인원", "Expected participants"),
    "force_min_level": ("최소 조정 단계", "Minimum review level"),
    "restricted_equipment": ("사용 제한 장비", "Restricted equipment"),
    "event_equipment": ("이벤트 사용 장비", "Event equipment"),
    "matched_restricted_equipment": ("충돌 장비", "Conflicting equipment"),
    "space_alcohol_policy": ("공간 음주 정책", "Space alcohol policy"),
    "event_alcohol_policy": ("이벤트 음주 계획", "Event alcohol policy"),
    "space_food_policy": ("공간 음식 정책", "Space food policy"),
    "space_food_policy_code": ("공간 음식 정책 코드", "Space food policy code"),
    "event_food_policy": ("이벤트 음식 계획", "Event food plan"),
    "space_operation_period_type": ("공간 운영 기간", "Space operation period"),
    "space_operation_start_date": ("공간 운영 시작일", "Space operation start date"),
    "space_operation_end_date": ("공간 운영 종료일", "Space operation end date"),
    "event_activity_date": ("이벤트 시작일", "Event start date"),
    "event_activity_end_date": ("이벤트 종료일", "Event end date"),
    "event_start_time": ("이벤트 시작 시간", "Event start time"),
    "event_end_time": ("이벤트 종료 시간", "Event end time"),
    "period_matched": ("운영 기간 일치 여부", "Operating period matched"),
    "time_matched": ("운영 시간 일치 여부", "Operating time matched"),
    "schedule_exception_kind": ("일정 예외 유형", "Schedule exception type"),
    "operating_weekday_enabled": ("운영 요일 여부", "Operating weekday enabled"),
    "approval_method": ("운영 승인 방법", "Approval method"),
    "space_allowed_decibel": ("공간 소음 기준", "Space noise limit"),
    "event_noise_level": ("모임 소음 유형", "Event noise type"),
    "space_noise_context": ("공간 소음 환경", "Space noise context"),
    "space_operation_hours": ("공간 운영시간", "Space operating hours"),
    "matched_keywords": ("판정에 사용한 키워드", "Assessment keywords"),
    "event_activity": ("모임 활동 내용", "Event activity"),
    "event_participation": ("참여자 관리 방식", "Participant management"),
    "event_special_requests": ("모임 특별 요청", "Event special requests"),
    "space_outcome": ("공간 활동 목표", "Space activity goals"),
}

_COUNT_DETAIL_KEYS = {"max_capacity", "min_capacity", "expected_participants"}
_MATCH_DETAIL_KEYS = {"period_matched", "time_matched"}
_POLICY_CODE_EN_LABELS = {
    "ALWAYS": "Always",
    "SPECIFIC": "Specific period",
    "IMMEDIATE": "Instantly approved",
    "CONDITIONAL_CHECK": "Conditional review required",
    "DELIBERATION_REQUIRED": "Deliberation required",
    "LIGHT_DELIBERATION": "Light adjustment",
    "GENERAL_DELIBERATION": "Peer adjustment",
    "AUTO_PASS": "Automatically approved",
}


def _localized_detail_value_preserving_type(value: Any, locale: str) -> Any:
    """Translate only display codes while retaining the response JSON shape."""
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        raw = value.strip()
        if normalize_locale(locale) == "en":
            return _POLICY_CODE_EN_LABELS.get(raw.upper(), raw)
        return display_rule_value(raw)
    if isinstance(value, list):
        return [_localized_detail_value_preserving_type(item, locale) for item in value]
    if isinstance(value, tuple):
        return tuple(_localized_detail_value_preserving_type(item, locale) for item in value)
    if isinstance(value, dict):
        return {key: _localized_detail_value_preserving_type(item, locale) for key, item in value.items()}
    return value


def _display_policy_check_detail_value(key: str, value: Any, locale: str) -> str:
    """Format machine-readable policy evidence for a user-facing diagnostic card."""
    is_english = normalize_locale(locale) == "en"
    if value is None:
        return "Not set" if is_english else "미설정"
    if key in _MATCH_DETAIL_KEYS and isinstance(value, bool):
        if is_english:
            return "Matched" if value else "Not matched"
        return "일치" if value else "불일치"
    if isinstance(value, bool):
        return ("Yes" if value else "No") if is_english else ("예" if value else "아니오")

    normalized = display_rule_value(value)
    if isinstance(normalized, list):
        text = ", ".join(str(item) for item in normalized if str(item).strip())
    else:
        text = str(normalized).strip()
    if key in _COUNT_DETAIL_KEYS and text.isdigit():
        return f"{text} people" if is_english else f"{text}명"
    if key == "space_allowed_decibel" and text and not text.lower().endswith("db"):
        return f"{text}dB"
    return text


def _detail_display(details: dict[str, Any], key: str, locale: str) -> str | None:
    """Return a concise, localized detail value when the policy check recorded it."""
    if key not in details or details[key] is None:
        return None
    return _display_policy_check_detail_value(key, details[key], locale)


def _join_values(*values: str | None, separator: str = ", ") -> str | None:
    parts = [value for value in values if value]
    return separator.join(parts) if parts else None


def _violation_summary(item: dict[str, Any], locale: str) -> dict[str, Any] | None:
    """Build the drawer-ready evidence shown only for WARN/FAIL policy items.

    This is intentionally derived from the stored item evidence so historical proposal
    checks receive the same contract as newly created checks.  It contains no internal
    user, space, or event identifiers.
    """
    status = str(item.get("status") or "").upper()
    if status not in {"WARN", "FAIL"}:
        return None

    details = item.get("raw_details") if isinstance(item.get("raw_details"), dict) else item.get("details")
    details = details if isinstance(details, dict) else {}
    sequence = int(item.get("sequence") or 0)
    is_english = normalize_locale(locale) == "en"
    reason = str(item.get("reason") or "")
    summary: dict[str, Any] = {
        "status": status,
        "reason": reason,
        "space_rule": None,
        "event_value": None,
        "comparison": None,
        "recommended_action": (
            "Review the condition with the space provider" if is_english else "공간 제공자와 해당 조건을 확인해 주세요."
        ),
    }

    if sequence == 4:
        capacity = _detail_display(details, "max_capacity", locale)
        participants = _detail_display(details, "expected_participants", locale)
        if capacity:
            summary["space_rule"] = {"label": "Maximum capacity" if is_english else "공간 최대 수용 인원", "value": capacity}
        if participants:
            summary["event_value"] = {"label": "Expected participants" if is_english else "모임 신청 인원", "value": participants}
        if capacity and participants:
            if _parse_int(details.get("expected_participants")) > _parse_int(details.get("max_capacity")):
                summary["comparison"] = f"{participants} > {capacity}"
                summary["recommended_action"] = (
                    f"Reduce participants to {capacity} or fewer" if is_english else f"참여 인원을 {capacity} 이하로 변경해 주세요."
                )
            else:
                summary["comparison"] = (
                    f"{participants} ≤ {capacity}; nearing capacity (80% or more)"
                    if is_english else f"{participants} ≤ {capacity}; 수용 인원의 80% 이상으로 최대 인원에 근접함"
                )
                summary["recommended_action"] = (
                    "Confirm attendance and space management within the capacity limit"
                    if is_english else "허용 인원 내에서 실제 참석 인원과 공간 운영 방식을 확인해 주세요."
                )
        return summary

    if sequence == 13:
        minimum = _detail_display(details, "min_capacity", locale)
        participants = _detail_display(details, "expected_participants", locale)
        if minimum:
            summary["space_rule"] = {"label": "Minimum participants" if is_english else "공간 최소 이용 인원", "value": minimum}
        if participants:
            summary["event_value"] = {"label": "Expected participants" if is_english else "모임 신청 인원", "value": participants}
        if minimum and participants:
            summary["comparison"] = f"{participants} < {minimum}"
            summary["recommended_action"] = (
                f"Increase participants to at least {minimum}"
                if is_english else f"참여 인원을 {minimum} 이상으로 변경해 주세요."
            )
        return summary

    if sequence == 6:
        restricted = _detail_display(details, "restricted_equipment", locale)
        requested = _detail_display(details, "event_equipment", locale)
        conflict = _detail_display(details, "matched_restricted_equipment", locale)
        if restricted:
            summary["space_rule"] = {"label": "Restricted equipment" if is_english else "공간 사용 제한 장비", "value": restricted}
        if requested:
            summary["event_value"] = {"label": "Requested equipment" if is_english else "모임 사용 장비", "value": requested}
        if conflict:
            summary["comparison"] = (
                f"Conflicting equipment: {conflict}" if is_english else f"제한 장비와 일치: {conflict}"
            )
        if conflict:
            summary["recommended_action"] = (
                "Remove the restricted equipment or agree on an alternative with the space provider"
                if is_english else "제한 장비를 제외하거나 공간 제공자와 대체 장비를 협의해 주세요."
            )
        else:
            summary["comparison"] = "Equipment scale requires an operational safety review" if is_english else "장비 규모와 설치·운영 안전 확인이 필요함"
            summary["recommended_action"] = (
                "Confirm installation, power and safety measures for the requested equipment"
                if is_english else "사용 장비의 설치 위치·전력·안전 조치를 공간 제공자와 확인해 주세요."
            )
        return summary

    if sequence == 7:
        space_policy = _join_values(
            _detail_display(details, "space_alcohol_policy", locale),
            _detail_display(details, "space_food_policy", locale),
        )
        event_policy = _join_values(
            _detail_display(details, "event_alcohol_policy", locale),
            _detail_display(details, "event_food_policy", locale),
        )
        if space_policy:
            summary["space_rule"] = {"label": "Space food and alcohol policy" if is_english else "공간 식음료·음주 규칙", "value": space_policy}
        if event_policy:
            summary["event_value"] = {"label": "Event food and alcohol plan" if is_english else "모임 식음료·음주 계획", "value": event_policy}
        rule_conflict = details.get("food_check_type") in {"ALCOHOL_CONFLICT", "FOOD_CONFLICT"} or (
            "food_check_type" not in details and space_policy and event_policy
        )
        if rule_conflict:
            summary["comparison"] = "Conflict detected" if is_english else "공간 규칙과 모임 계획이 충돌함"
            summary["recommended_action"] = (
                "Change the food or alcohol plan to comply with the space policy"
                if is_english else "공간 규칙에 맞게 음식 또는 음주 계획을 변경해 주세요."
            )
        else:
            summary["comparison"] = "Food and alcohol operations require a hygiene and safety review" if is_english else "조리·판매·음주 계획의 위생·안전 확인이 필요함"
            summary["recommended_action"] = (
                "Discuss hygiene, cleanup and safe alcohol management with the space provider"
                if is_english else "음식 위생·정리 방법과 음주 안전 관리 계획을 공간 제공자와 협의해 주세요."
            )
        return summary

    if sequence == 9:
        event_period = _join_values(
            _detail_display(details, "event_activity_date", locale),
            _detail_display(details, "event_activity_end_date", locale),
            separator=" ~ ",
        )
        event_time = _join_values(
            _detail_display(details, "event_start_time", locale),
            _detail_display(details, "event_end_time", locale),
            separator=" ~ ",
        )
        if event_period or event_time:
            summary["event_value"] = {
                "label": "Requested schedule" if is_english else "모임 신청 일정",
                "value": _join_values(event_period, event_time, separator=" ") or "",
            }
        operating_hours = _detail_display(details, "space_operation_hours", locale)
        operating_period = _join_values(
            _detail_display(details, "space_operation_start_date", locale),
            _detail_display(details, "space_operation_end_date", locale), separator=" ~ ",
        )
        if operating_hours or operating_period:
            summary["space_rule"] = {"label": "Space operating schedule" if is_english else "공간 운영 일정", "value": _join_values(operating_period, operating_hours) or ""}
        if details.get("schedule_exception_kind") == "SPACE_CLOSED_HOLIDAY":
            summary["space_rule"] = {"label": "Holiday policy" if is_english else "공간 공휴일 운영 규칙", "value": "Closed on public holidays" if is_english else "공휴일 휴무"}
            summary["comparison"] = "Requested day is a closed public holiday" if is_english else "신청일이 공휴일 휴무일임"
            summary["recommended_action"] = "Change the date or obtain the space provider's explicit exception approval through peer adjustment" if is_english else "날짜를 변경하거나 함께조정에서 공간 제공자의 명시적 예외 승인을 받아 주세요."
        elif details.get("schedule_exception_kind") == "SPACE_CLOSED_WEEKDAY":
            summary["comparison"] = "Requested day is regularly closed" if is_english else "신청일이 정기 미운영 요일임"
            summary["recommended_action"] = "Request an exception through peer adjustment" if is_english else "운영 요일로 변경하거나 함께조정에서 공간 제공자의 예외 승인을 받아 주세요."
        elif details.get("period_matched") is False or details.get("time_matched") is False:
            summary["comparison"] = "Outside operating period or hours" if is_english else "공간 운영 가능 기간 또는 시간을 벗어남"
            summary["recommended_action"] = "Change the schedule or request light adjustment" if is_english else "운영 일정에 맞게 변경하거나 운영시간 초과에 대한 간단조정을 요청해 주세요."
        else:
            summary["comparison"] = "Late-night operations need confirmation" if is_english else "야간 이용의 운영·안전 확인이 필요함"
            summary["recommended_action"] = "Confirm late-night use with the space provider" if is_english else "공간 제공자와 야간 이용 가능 여부와 안전 조치를 확인해 주세요."
        return summary

    if sequence == 12:
        approval_method = _detail_display(details, "approval_method", locale)
        if approval_method:
            summary["space_rule"] = {"label": "Approval policy" if is_english else "공간 운영 승인 정책", "value": approval_method}
        summary["recommended_action"] = (
            "Follow the adjustment process required by the space approval policy"
            if is_english
            else "공간 승인 정책에 맞는 조정 절차를 진행해 주세요."
        )
        return summary

    if sequence == 5:
        noise_limit = _detail_display(details, "space_allowed_decibel", locale)
        noise_context = _detail_display(details, "space_noise_context", locale)
        event_noise = _detail_display(details, "event_noise_level", locale)
        if noise_limit or noise_context:
            summary["space_rule"] = {"label": "Space noise conditions" if is_english else "공간 소음 기준·환경", "value": _join_values(noise_limit, noise_context) or ""}
        if event_noise:
            summary["event_value"] = {"label": "Requested noise type" if is_english else "모임 신청 소음 유형", "value": event_noise}
        summary["comparison"] = "Review based on noise type; event decibels are not measured" if is_english else "소음 유형에 따른 영향 검토가 필요함. 모임의 실제 dB는 측정되지 않음"
        summary["recommended_action"] = (
            "Reduce noise impact or discuss operational safeguards with the space provider"
            if is_english
            else "소음 영향을 낮추거나 공간 제공자와 운영 안전 조치를 협의해 주세요."
        )
    elif sequence == 1:
        if "has_responsible_operator" in details and "has_shared_operations" in details:
            summary["comparison"] = (
                f"Responsible operator: {details['has_responsible_operator']}; shared operations: {details['has_shared_operations']}"
                if is_english else f"운영 책임자 확인: {'확인됨' if details['has_responsible_operator'] else '정보 부족'}; 역할 분담 확인: {'확인됨' if details['has_shared_operations'] else '정보 부족'}"
            )
        summary["recommended_action"] = "Confirm the responsible operator and division of tasks" if is_english else "공간 제공자와 운영 책임자·역할 분담을 확인해 주세요."
    elif sequence == 8:
        participation = _detail_display(details, "event_participation", locale)
        if participation:
            summary["event_value"] = {"label": "Participant management" if is_english else "모임 참여 방식", "value": participation}
        summary["comparison"] = "Public or external participation needs access management" if is_english else "공개·외부 참여에 따른 입장 관리 확인이 필요함"
        summary["recommended_action"] = (
            "Clarify participant management and access controls" if is_english else "참여자 관리 방식과 입장 범위를 구체화해 주세요."
        )
    elif sequence in {2, 3, 10, 11}:
        event_detail = _detail_display(details, "event_special_requests" if sequence == 11 else "event_activity", locale)
        if event_detail:
            summary["event_value"] = {"label": "Event request" if is_english else "모임 신청 내용", "value": event_detail}
        if sequence == 10:
            outcome = _detail_display(details, "space_outcome", locale)
            if outcome:
                summary["space_rule"] = {"label": "Space activity goals" if is_english else "공간 활동 목표", "value": outcome}
            summary["comparison"] = "Space goals and requested activity need alignment review" if is_english else "공간 활동 목표와 모임 목적의 정합성 확인이 필요함"
            if status == "WARN":
                summary["comparison"] = "Different wording does not establish a conflict with the space goals" if is_english else "표현이 다르다는 이유만으로 공간 목적 위배를 확정할 수 없음"
                summary["recommended_action"] = "Confirm how the activity relates to the space goals and clarify its purpose if needed" if is_english else "공간 활동 목표와 모임 목적의 관련성을 확인하고, 필요한 경우 활동 설명을 보완해 주세요."
                return summary
        else:
            keywords = _detail_display(details, "matched_keywords", locale)
            summary["comparison"] = (
                (f"Review triggered by keywords: {keywords}" if is_english else f"판정에 사용한 키워드: {keywords}")
                if keywords else ("Insufficient information to classify the activity" if is_english else "활동을 분류하기에 정보가 부족하여 확인이 필요함")
            )
        summary["recommended_action"] = (
            "Provide more detail and discuss the condition through peer adjustment"
            if is_english
            else "활동 내용을 보완해 함께조정에서 조건을 협의해 주세요."
        )
    if summary["comparison"] is None:
        summary["comparison"] = "Assessment evidence was not stored in this record" if is_english else "이전 검토 기록에 상세 근거값이 저장되어 있지 않습니다."
    return summary


def with_policy_check_display_details(result: dict[str, Any], locale: str | None = None, *, adjustment_required: bool = False) -> dict[str, Any]:
    """Localize policy evidence for API responses without changing persisted data.

    The existing Trust Check UI renders ``details`` generically. To make that UI locale-aware
    without breaking FE property access, the response keeps each ``details`` key and JSON type
    unchanged. Only string code values are localized. The original code-oriented dictionary is
    retained as ``raw_details`` for any client that needs the source code values.
    """
    payload = deepcopy(result)
    response_locale = normalize_locale(locale)
    review_result = payload.get("review_result") if isinstance(payload.get("review_result"), dict) else {}
    adjustment_required = adjustment_required or review_result.get("status") in {"LIGHT_DELIBERATION", "GENERAL_DELIBERATION"}
    for collection_key in ("items", "mismatch_items"):
        collection = payload.get(collection_key)
        if not isinstance(collection, list):
            continue
        for item in collection:
            if not isinstance(item, dict):
                continue
            if item.get("sequence") == 10:
                item["title"] = "Space purpose check" if response_locale == "en" else "공간 목적 확인"
            raw_details = item.get("details") if isinstance(item.get("details"), dict) else {}
            # Normalize only the known legacy word-matching verdict, preserving
            # the stored approval state and any independently justified FAIL.
            if item.get("sequence") == 10 and item.get("status") == "FAIL" and item.get("reason") == LEGACY_OUTCOME_FAIL_REASON:
                item["status"] = "WARN"
                item["reason"] = OUTCOME_REVIEW_REASON
            # Older checks stored capacity overruns as WARN. Use their recorded
            # comparison, without re-evaluating current rules or approval state.
            if (
                item.get("sequence") == 4
                and item.get("status") == "WARN"
                and _parse_int(raw_details.get("max_capacity")) > 0
                and _parse_int(raw_details.get("expected_participants")) > _parse_int(raw_details.get("max_capacity"))
            ):
                item["status"] = "FAIL"
            display_details: list[dict[str, Any]] = []
            for key, value in raw_details.items():
                labels = POLICY_CHECK_DETAIL_LABELS.get(key, (key, key))
                display_details.append(
                    {
                        "key": key,
                        "label": labels[1] if response_locale == "en" else labels[0],
                        "value": value,
                        "display_value": _display_policy_check_detail_value(key, value, response_locale),
                    }
                )
            item["raw_details"] = deepcopy(raw_details)
            item["details"] = {
                key: _localized_detail_value_preserving_type(value, response_locale)
                for key, value in item["raw_details"].items()
            }
            item["display_details"] = display_details
            if item.get("status") in {"WARN", "FAIL"}:
                needs_adjustment = adjustment_required or item["status"] == "FAIL"
                item["status_label"] = ("Adjustment required" if needs_adjustment else "Confirmation required") if response_locale == "en" else ("조정 필요" if needs_adjustment else "확인 필요")
                # Presentation follows the required action; WARN remains a warning verdict.
                item["status_theme"] = "red" if needs_adjustment else "yellow"
                item["status_dot_color"] = item["status_theme"]
            violation_summary = _violation_summary(item, response_locale)
            if violation_summary:
                violation_summary["status_label"] = item["status_label"]
                violation_summary["status_theme"] = item["status_theme"]
                violation_summary["status_dot_color"] = item["status_dot_color"]
                item["violation_summary"] = violation_summary
    if isinstance(payload.get("items"), list):
        for status, count_key in (("WARN", "warn_count"), ("FAIL", "fail_count")):
            if count_key in payload:
                payload[count_key] = sum(isinstance(item, dict) and item.get("status") == status for item in payload["items"])
    payload["locale"] = response_locale
    return payload


def _text(values: List[Any]) -> str:
    parts: list[str] = []
    for value in values:
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str) and item.strip():
                    parts.append(item.strip())
        elif isinstance(value, dict):
            for item in value.values():
                if isinstance(item, str) and item.strip():
                    parts.append(item.strip())
    return " ".join(parts).lower()


def _string_items(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError, json.JSONDecodeError):
            parsed = None
        if isinstance(parsed, list):
            return _string_items(parsed)
        return [item.strip() for item in re.split(r"[,/|]", text) if item.strip()]
    if isinstance(value, list):
        items: list[str] = []
        for item in value:
            items.extend(_string_items(item))
        return items
    return [str(value).strip()] if str(value).strip() else []


def _normalize_approval_method(value: Any) -> str:
    if value is None:
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    upper = raw.upper()
    compact = re.sub(r"\s+", "", raw)

    if upper in {"IMMEDIATE", "AUTO_APPROVE", "AUTO_PASS"} or compact in {"바로진행가능", "자동승인", "자동허가", "즉시승인"}:
        return "IMMEDIATE"
    if upper == "CONDITIONAL_CHECK" or "조건부" in compact or compact in {"확인필요", "관리자확인필요"}:
        return "CONDITIONAL_CHECK"
    if upper in {"DELIBERATION_REQUIRED", "ADJUSTMENT_REQUIRED", "REVIEW_REQUIRED"}:
        return "DELIBERATION_REQUIRED"
    if any(keyword in compact for keyword in ("조정필요", "숙의필수", "숙의필요", "함께조정")):
        return "DELIBERATION_REQUIRED"
    return upper


def _space_approval_method(space: Any, admin_rules: dict) -> str:
    for value in (
        admin_rules.get("approval_method"),
        admin_rules.get("approvalMethod"),
        getattr(space, "approval_method", None),
    ):
        normalized = _normalize_approval_method(value)
        if normalized:
            return normalized
    return ""


def _status_item(seq: int, title: str, risk: str, status: str, reason: str, details: Optional[dict] = None) -> dict:
    return {
        "sequence": seq,
        "title": title,
        "risk": risk,
        "status": status,  # PASS | WARN | FAIL
        "reason": reason,
        "details": details or {},
        "matched": status == "PASS",
    }


def _contains_any(text: str, keywords: tuple[str, ...]) -> bool:
    return any(keyword in text for keyword in keywords)


def _parse_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y.%m.%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _parse_time(value: Any) -> time | None:
    if isinstance(value, time):
        return value
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r"(\d{1,2})\s*[:시]\s*(\d{2})?", text)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        return None
    return time(hour, minute)


def _time_to_minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def _extract_time_range(value: Any) -> tuple[time, time] | None:
    if not isinstance(value, str):
        return None
    text = value.replace("–", "-").replace("—", "-").replace("~", "-")
    matches = re.findall(r"(\d{1,2}\s*[:시]\s*\d{0,2})", text)
    if len(matches) < 2:
        return None
    start = _parse_time(matches[0])
    end = _parse_time(matches[1])
    if start is None or end is None:
        return None
    return start, end


def _time_range_contains(allowed_start: time, allowed_end: time, event_start: time, event_end: time) -> bool:
    allowed_start_min = _time_to_minutes(allowed_start)
    allowed_end_min = _time_to_minutes(allowed_end)
    event_start_min = _time_to_minutes(event_start)
    event_end_min = _time_to_minutes(event_end)
    if allowed_end_min < allowed_start_min:
        allowed_end_min += 24 * 60
        if event_start_min < allowed_start_min:
            event_start_min += 24 * 60
        if event_end_min < allowed_start_min:
            event_end_min += 24 * 60
    if event_end_min < event_start_min:
        event_end_min += 24 * 60
    return allowed_start_min <= event_start_min and event_end_min <= allowed_end_min


def _space_admin_rules(space: Any) -> dict:
    rule_sets = [
        rule_set
        for rule_set in (getattr(space, "space_rule_sets", None) or [])
        if getattr(rule_set, "deleted_at", None) is None
    ]
    active_rule_set = next((rule_set for rule_set in rule_sets if getattr(rule_set, "is_active", False)), None)
    fallback_rule_set = active_rule_set or (rule_sets[0] if rule_sets else None)
    if fallback_rule_set is not None:
        admin_rules = getattr(fallback_rule_set, "admin_rules", None)
        if isinstance(admin_rules, dict):
            return admin_rules
        if isinstance(admin_rules, str) and admin_rules.strip():
            try:
                parsed = json.loads(admin_rules)
            except json.JSONDecodeError:
                return {}
            return parsed if isinstance(parsed, dict) else {}
    return {}


def _space_max_capacity(space: Any, admin_rules: dict) -> int:
    for value in (
        getattr(space, "max_capacity", None),
        admin_rules.get("max_capacity"),
        admin_rules.get("capacity"),
        admin_rules.get("max_participants"),
    ):
        parsed = _parse_int(value)
        if parsed > 0:
            return parsed
    return 0


def _is_alcohol_restricted(policy_text: str) -> bool:
    return _contains_any(policy_text, ("음주 금지", "주류 금지", "알코올 금지", "음주 불가", "주류 불가", "반입 금지", "alcohol prohibited", "no alcohol"))


def _is_alcohol_limited(policy_text: str) -> bool:
    return _contains_any(policy_text, ("제한", "조건부", "허가", "승인", "limited", "conditional"))


def _is_alcohol_requested(policy_text: str) -> bool:
    if not policy_text:
        return False
    if _contains_any(policy_text, ("없음", "금지", "불가", "no alcohol")):
        return False
    return _contains_any(policy_text, ("제한적 음주", "음주", "주류", "술", "맥주", "와인", "alcohol"))


def _is_food_restricted(policy_text: str, policy_code: Any = None) -> bool:
    code = str(policy_code or "").strip().upper()
    if code == "NO_FOOD_DRINK":
        return True
    if code in {"LIGHT_SNACKS_ALLOWED", "MEALS_ALLOWED"}:
        return False
    return _contains_any(policy_text, ("음식 금지", "식음료 금지", "음식물 반입 금지", "취식 금지", "취사 불가", "조리 금지", "반입 금지", "no food"))


def _is_food_requested(policy_text: str) -> bool:
    if not policy_text:
        return False
    if _contains_any(policy_text, ("없음", "금지", "불가", "no food")):
        return False
    return _contains_any(policy_text, ("다과", "스낵", "음식", "식사", "도시락", "배달", "조리", "요리", "취사", "판매", "food", "meal", "snack"))


def _is_alcohol_restricted_by_context(policy_text: str, policy_code: Any = None) -> bool:
    code = str(policy_code or "").strip().upper()
    if code == "NO_ALCOHOL":
        return True
    if code in {"LIMITED_ALCOHOL", "ALCOHOL_ALLOWED"}:
        return False
    return _is_alcohol_restricted(policy_text)


def _is_closed_operating_weekday(space: Any, activity_date: Any) -> bool:
    event_date = _parse_date(activity_date)
    if event_date is None:
        return False
    schedule = getattr(space, "weekly_operating_schedule", None)
    if isinstance(schedule, dict):
        days = schedule.get("days") or schedule.get("weekly") or []
        matching = next((item for item in days if isinstance(item, dict) and int(item.get("weekday", -1)) == event_date.weekday()), None)
        return matching is None or not bool(matching.get("enabled", True))
    opening_hours = getattr(space, "opening_hours", None)
    if not isinstance(opening_hours, dict):
        return False
    weekday = event_date.strftime("%A").lower()
    raw = str(opening_hours.get(weekday) or "").strip().lower()
    return raw in {"closed", "휴무", "없음", "-"} or "closed" in raw


def _match_opening_hours(space: Any, start_time: Optional[str], end_time: Optional[str], activity_date: Any = None, admin_rules: dict | None = None) -> bool | None:
    event_start = _parse_time(start_time)
    event_end = _parse_time(end_time)
    if event_start is None or event_end is None:
        return None
    candidates: list[Any] = []
    opening_hours = getattr(space, "opening_hours", None)
    if isinstance(opening_hours, dict):
        event_date = _parse_date(activity_date)
        weekday_key = event_date.strftime("%A").lower() if event_date else None
        candidates.extend(
            value
            for value in (
                opening_hours.get("daily"),
                opening_hours.get(weekday_key) if weekday_key else None,
                opening_hours.get("weekday"),
                opening_hours.get("weekdays"),
                opening_hours.get("operation_hours"),
                opening_hours.get("summary"),
            )
            if value
        )
    if admin_rules:
        candidates.extend(
            value
            for value in (
                admin_rules.get("operation_hours"),
                admin_rules.get("opening_hours"),
                admin_rules.get("operation_time"),
            )
            if value
        )
    for candidate in candidates:
        allowed_range = _extract_time_range(candidate)
        if allowed_range is None:
            continue
        return _time_range_contains(allowed_range[0], allowed_range[1], event_start, event_end)
    return None


def _match_operation_period(space: Any, event_start_date: Any, event_end_date: Any, admin_rules: dict) -> bool | None:
    start_date = _parse_date(event_start_date)
    end_date = _parse_date(event_end_date) or start_date
    if start_date is None or end_date is None:
        return None

    operation_period_raw = admin_rules.get("operation_period")
    if isinstance(operation_period_raw, dict):
        period_type_raw = (
            getattr(space, "operation_period_type", None)
            or admin_rules.get("operation_period_type")
            or operation_period_raw.get("type")
            or operation_period_raw.get("period_type")
        )
        operation_period = str(operation_period_raw.get("label") or "").strip()
        raw_start = operation_period_raw.get("start") or operation_period_raw.get("start_date")
        raw_end = operation_period_raw.get("end") or operation_period_raw.get("end_date")
    else:
        period_type_raw = getattr(space, "operation_period_type", None) or admin_rules.get("operation_period_type")
        operation_period = str(operation_period_raw or "").strip()
        raw_start = None
        raw_end = None

    period_type = str(period_type_raw or "").strip().upper()
    if "상시" in str(period_type_raw or "") or "상시" in operation_period:
        period_type = "ALWAYS"
    elif "특정" in str(period_type_raw or "") or "특정" in operation_period:
        period_type = "SPECIFIC"

    allowed_start = _parse_date(
        getattr(space, "operation_start_date", None)
        or admin_rules.get("operation_start_date")
        or admin_rules.get("operationPeriodStartDate")
        or admin_rules.get("operation_period_start_date")
        or admin_rules.get("operation_period_start")
        or admin_rules.get("period_start")
        or admin_rules.get("start_date")
        or admin_rules.get("startDate")
        or raw_start
    )
    allowed_end = _parse_date(
        getattr(space, "operation_end_date", None)
        or admin_rules.get("operation_end_date")
        or admin_rules.get("operationPeriodEndDate")
        or admin_rules.get("operation_period_end_date")
        or admin_rules.get("operation_period_end")
        or admin_rules.get("period_end")
        or admin_rules.get("end_date")
        or admin_rules.get("endDate")
        or raw_end
    )
    if operation_period and not (allowed_start and allowed_end):
        matches = re.findall(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}", operation_period)
        if len(matches) >= 2:
            allowed_start = _parse_date(matches[0])
            allowed_end = _parse_date(matches[1])

    if period_type in {"ALWAYS", "상시"} and not (allowed_start and allowed_end):
        return True
    if period_type in {"SPECIFIC", "특정기간", "특정 기간"} and not (allowed_start and allowed_end):
        return False
    if not (allowed_start and allowed_end):
        return None
    return allowed_start <= start_date and end_date <= allowed_end


def _requested_operating_hours(space: Any, activity_date: Any, admin_rules: dict) -> str | None:
    """Keep the applicable weekday's rule as evidence at the time of the check."""
    event_date = _parse_date(activity_date)
    schedule = getattr(space, "weekly_operating_schedule", None)
    if event_date and isinstance(schedule, dict):
        days = schedule.get("days") or schedule.get("weekly") or []
        day = next((item for item in days if isinstance(item, dict) and int(item.get("weekday", -1)) == event_date.weekday()), None)
        weekday = event_date.strftime("%A")
        if day is None or not day.get("enabled", True):
            return f"{weekday}: closed"
        start, end = day.get("start_time"), day.get("end_time")
        return f"{weekday}: {start} ~ {end}" if start and end else None
    hours = getattr(space, "opening_hours", None)
    weekday_key = event_date.strftime("%A").lower() if event_date else None
    candidates = [hours.get(key) for key in ("daily", weekday_key, "weekday", "weekdays", "operation_hours", "summary")] if isinstance(hours, dict) else []
    candidates.extend(admin_rules.get(key) for key in ("operation_hours", "opening_hours", "operation_time"))
    for candidate in candidates:
        allowed_range = _extract_time_range(candidate)
        if allowed_range:
            return f"{allowed_range[0].strftime('%H:%M')} ~ {allowed_range[1].strftime('%H:%M')}"
    return None


def evaluate_event_policy_checks(space: Any, event_payload: Dict[str, Any], *, approved_schedule_exception: str | None = None) -> Dict[str, Any]:
    title = event_payload.get("title")
    categories = event_payload.get("categories") or []
    purpose = event_payload.get("purpose")
    participation_mode = event_payload.get("participation_mode") or ""
    equipment_types = event_payload.get("equipment_types") or []
    noise_level = event_payload.get("noise_level") or ""
    food_policy = event_payload.get("food_policy") or ""
    alcohol_policy = event_payload.get("alcohol_policy") or ""
    activity_date = event_payload.get("activity_date")
    activity_end_date = event_payload.get("activity_end_date")
    start_time = event_payload.get("start_time")
    end_time = event_payload.get("end_time")
    expected_participants = _parse_int(event_payload.get("expected_participants"))
    special_requests = event_payload.get("special_requests") or ""
    admin_rules = _space_admin_rules(space)

    full_text = _text([title, purpose, categories, special_requests])
    rules_text = _text(
        [
            admin_rules,
            getattr(space, "management_settings", None),
            getattr(space, "operation_schedule", None),
            getattr(space, "noise_settings", None),
            getattr(space, "safety_info", None),
            getattr(space, "approval_conditions_keywords", None),
        ]
    )
    outcome_text = _text([getattr(space, "outcome_affordances", None), getattr(space, "norms", None), getattr(space, "memory_narrative", None)])

    items: list[dict] = []

    # 1. 공간 사용 공동 책임 (S4) -> 정책표: 기본 확인(✔), 부족 시 경량 조정(△)
    has_steward = _contains_any(rules_text, ("steward", "스튜어드", "운영자", "관리 담당", "책임"))
    shared_ops = _contains_any(rules_text, ("공동", "협력", "분담", "체크리스트"))
    if has_steward and shared_ops:
        items.append(_status_item(1, "공간 사용에 대한 공동 책임", "공간 운영 구조 / S4 운영 이력", "PASS", "운영 책임 구조와 분담 방식이 확인됩니다."))
    else:
        items.append(_status_item(1, "공간 사용에 대한 공동 책임", "공간 운영 구조 / S4 운영 이력", "WARN", "운영 책임자·분담 방식 확인이 필요합니다."))

    # 2. 활동 형태 (E1) -> 정책표: PASS 또는 FAIL
    activity_text = _text([title, categories, purpose])
    if _contains_any(activity_text, ("공연", "파티", "축제", "라이브", "마켓")):
        items.append(_status_item(2, "활동 형태 (이벤트)", "이벤트 활동 강도 / E1", "FAIL", "고강도 활동 유형으로 추가 숙의가 필요할 수 있습니다."))
    elif _contains_any(activity_text, ("토론", "회의", "워크숍", "강연", "전시")):
        items.append(_status_item(2, "활동 형태 (이벤트)", "이벤트 활동 강도 / E1", "PASS", "활동 형태가 기준 범위 내입니다."))
    else:
        items.append(_status_item(2, "활동 형태 (이벤트)", "이벤트 활동 강도 / E1", "WARN", "활동 형태 분류가 모호해 확인이 필요합니다."))

    # 3. 활동 주제 민감도 (E5 + Outcome)
    if _contains_any(full_text, ("정치", "종교", "선거", "집회", "시위", "갈등")):
        items.append(_status_item(3, "활동 주제 민감도 (이벤트)", "공간 규칙 충돌 여부 / E5", "FAIL", "민감 주제 포함으로 규칙 충돌 검토가 필요합니다."))
    else:
        items.append(_status_item(3, "활동 주제 민감도 (이벤트)", "공간 규칙 충돌 여부 / E5", "PASS", "민감 주제 충돌이 확인되지 않습니다."))

    # 4. 최대 인원 수 (S3 + E2) -> 정책표: 경량 조정(△) 중심
    max_capacity = _space_max_capacity(space, admin_rules)
    if max_capacity > 0 and expected_participants > max_capacity:
        items.append(_status_item(4, "최대 인원 수 (이벤트)", "수용 능력 비교 / S3 + E2", "FAIL", "예상 인원이 공간 최대 수용 인원을 초과해 인원 조정이 필요합니다.", {"max_capacity": max_capacity, "expected_participants": expected_participants, "force_min_level": "LIGHT_DELIBERATION"}))
    elif max_capacity > 0 and expected_participants >= int(max_capacity * 0.8):
        items.append(_status_item(4, "최대 인원 수 (이벤트)", "수용 능력 비교 / S3 + E2", "WARN", "수용 인원 임계치에 근접했습니다.", {"max_capacity": max_capacity, "expected_participants": expected_participants}))
    else:
        items.append(_status_item(4, "최대 인원 수 (이벤트)", "수용 능력 비교 / S3 + E2", "PASS", "예상 인원이 수용 범위 내입니다.", {"max_capacity": max_capacity, "expected_participants": expected_participants}))

    min_capacity = _parse_int(getattr(space, "min_capacity", None) or admin_rules.get("min_capacity"))
    if min_capacity > 0 and expected_participants < min_capacity:
        items.append(_status_item(13, "최소 인원 수 (이벤트)", "최소 이용 인원 비교 / S3 + E2", "FAIL", "예상 인원이 공간 최소 이용 인원보다 적어 인원 조정이 필요합니다.", {"min_capacity": min_capacity, "expected_participants": expected_participants, "force_min_level": "LIGHT_DELIBERATION"}))

    # 5. 소음·환경 영향 (S1 + E5) -> 정책표: 충돌 시 FAIL
    residential_sensitive = _contains_any(_text([getattr(space, "land_use_type", ""), getattr(space, "neighbor_sensitivity", ""), getattr(space, "address", ""), rules_text]), ("residential", "주거", "민감", "quiet", "정숙"))
    high_noise = _contains_any(_text([noise_level, categories, title]), ("라이브", "공연", "파티", "큰 음향", "음악"))
    if high_noise and residential_sensitive:
        items.append(_status_item(5, "소음·환경 영향 (이벤트 + 공간)", "공간 위치 영향 / S1 + E5", "FAIL", "주거/정숙 환경과 소음 영향이 충돌할 가능성이 높습니다."))
    elif high_noise:
        items.append(_status_item(5, "소음·환경 영향 (이벤트 + 공간)", "공간 위치 영향 / S1 + E5", "FAIL", "소음 영향이 커 추가 숙의 검토가 필요합니다."))
    else:
        items.append(_status_item(5, "소음·환경 영향 (이벤트 + 공간)", "공간 위치 영향 / S1 + E5", "PASS", "소음 영향이 기준 범위 내입니다."))

    # 6. 장비·설비 사용 (E2 + S2) -> 정책표: 충돌 시 FAIL
    equip_text = _text([equipment_types, special_requests])
    event_equipment_items = _string_items(equipment_types)
    restricted_equipment_items = _string_items(
        admin_rules.get("restricted_equipment")
        or admin_rules.get("restricted_devices")
        or admin_rules.get("restricted_equipment_types")
        or admin_rules.get("usage_restricted_devices")
    )
    restricted_matches = sorted(
        {
            restricted
            for restricted in restricted_equipment_items
            if restricted and any(restricted in event_item or event_item in restricted for event_item in event_equipment_items if event_item)
        }
    )
    heavy_equipment = _contains_any(equip_text, ("조명", "무대", "대형", "음향"))
    if restricted_matches:
        items.append(
            _status_item(
                6,
                "장비·설비 사용 (이벤트)",
                "장비 규모 / S2 + E2",
                "FAIL",
                "공간에서 사용 제한한 장비가 이벤트 사용 장비에 포함되어 함께 조정이 필요합니다.",
                {
                    "restricted_equipment": restricted_equipment_items,
                    "event_equipment": event_equipment_items,
                    "matched_restricted_equipment": restricted_matches,
                    "force_min_level": "LIGHT_DELIBERATION",
                },
            )
        )
    elif heavy_equipment and _contains_any(_text([getattr(space, "space_type", ""), getattr(space, "safety_equipment_level", "")]), ("야외", "옥상", "low")):
        items.append(_status_item(6, "장비·설비 사용 (이벤트)", "장비 규모 / S2 + E2", "FAIL", "장비 규모 대비 공간 구조/안전 수준 확인이 필요합니다."))
    elif heavy_equipment:
        items.append(_status_item(6, "장비·설비 사용 (이벤트)", "장비 규모 / S2 + E2", "FAIL", "대형 장비 사용으로 추가 숙의 검토가 필요합니다."))
    else:
        items.append(_status_item(6, "장비·설비 사용 (이벤트)", "장비 규모 / S2 + E2", "PASS", "장비 사용이 기준 범위 내입니다."))

    # 7. 식음료·위생 (E5 + S2) -> 정책표: 충돌 시 FAIL
    food_event_text = _text([food_policy, categories, special_requests])
    food_text = _text([food_policy, alcohol_policy, categories, special_requests])
    food_rule_text = _text([admin_rules.get("food_policy"), admin_rules.get("food"), admin_rules.get("food_beverage_cost")])
    alcohol_rule_text = _text([admin_rules.get("alcohol_policy"), admin_rules.get("alcohol"), admin_rules.get("alcohol_rules")])
    alcohol_requested = _is_alcohol_requested(_text([alcohol_policy, categories, special_requests]))
    food_requested = _is_food_requested(food_event_text)
    alcohol_restricted = _is_alcohol_restricted_by_context(alcohol_rule_text, admin_rules.get("alcohol_policy_code")) or (
        _is_alcohol_limited(alcohol_rule_text) and alcohol_requested
    )
    food_restricted = _is_food_restricted(food_rule_text, admin_rules.get("food_policy_code")) or _contains_any(
        _text([getattr(space, "norms", None)]),
        ("음식 금지", "취사 불가", "조리 금지"),
    )
    if alcohol_restricted and alcohol_requested:
        items.append(_status_item(7, "식음료·위생 (공간 + 이벤트)", "공간 규칙 충돌 / S2 + E5", "FAIL", "이벤트 음주 계획이 공간 음주 정책과 충돌합니다.", {"space_alcohol_policy": admin_rules.get("alcohol_policy"), "event_alcohol_policy": alcohol_policy}))
    elif food_restricted and food_requested:
        items.append(_status_item(7, "식음료·위생 (공간 + 이벤트)", "공간 규칙 충돌 / S2 + E5", "FAIL", "이벤트 음식/식사 계획이 공간 음식 정책과 충돌합니다.", {"space_food_policy": admin_rules.get("food_policy"), "space_food_policy_code": admin_rules.get("food_policy_code"), "event_food_policy": food_policy}))
    elif _contains_any(food_text, ("조리", "판매", "음주", "술")):
        items.append(_status_item(7, "식음료·위생 (공간 + 이벤트)", "공간 규칙 충돌 / S2 + E5", "FAIL", "식음료·위생 이슈 가능성으로 추가 숙의 검토가 필요합니다."))
    else:
        items.append(_status_item(7, "식음료·위생 (공간 + 이벤트)", "공간 규칙 충돌 / S2 + E5", "PASS", "식음료·위생 조건이 기준 범위 내입니다."))

    # 8. 참여자 구성 (E4) -> 정책표: 공개/외부 중심이면 FAIL
    participation_text = _text([participation_mode, special_requests, title])
    if _contains_any(participation_text, ("공개", "외부", "public", "open")):
        items.append(_status_item(8, "참여자 구성 (이벤트)", "커뮤니티 영향 / E4", "FAIL", "외부 공개형 참여로 추가 숙의 검토가 필요합니다."))
    elif _contains_any(participation_text, ("초대", "invite")):
        items.append(_status_item(8, "참여자 구성 (이벤트)", "커뮤니티 영향 / E4", "PASS", "초대 기반 참여로 관리 가능한 범위입니다."))
    else:
        items.append(_status_item(8, "참여자 구성 (이벤트)", "커뮤니티 영향 / E4", "PASS", "내부 커뮤니티 중심 참여로 확인됩니다."))

    # 9. 운영 시간 (E3 + Baseline)
    first_day = _parse_date(activity_date)
    last_day = _parse_date(activity_end_date) or first_day
    activity_days = (
        [first_day + timedelta(days=offset) for offset in range((last_day - first_day).days + 1)]
        if first_day and last_day and last_day >= first_day else [activity_date]
    )
    period_match = _match_operation_period(space, activity_date, activity_end_date, admin_rules)
    parsed_start, parsed_end = _parse_time(start_time), _parse_time(end_time)
    opening_hours = getattr(space, "opening_hours", None)
    weekly_schedule = isinstance(getattr(space, "weekly_operating_schedule", None), dict)
    grouped_hours = isinstance(opening_hours, dict) and bool(opening_hours.keys() & {"weekday", "weekend"})
    if (
        (weekly_schedule or grouped_hours) and first_day and last_day and last_day >= first_day
        and parsed_start is not None and parsed_end is not None
    ):
        zone = space_zone(space)
        end_offset = timedelta(days=1) if parsed_end <= parsed_start else timedelta()
        schedule_codes = {
            schedule_availability_code(
                space, as_utc_naive(datetime.combine(day, parsed_start), zone),
                as_utc_naive(datetime.combine(day + end_offset, parsed_end), zone),
            )
            for day in activity_days
        }
        closed_weekday = "SPACE_CLOSED_WEEKDAY" in schedule_codes
        closed_holiday = "SPACE_CLOSED_HOLIDAY" in schedule_codes
        if "SPACE_OUTSIDE_OPERATION_PERIOD" in schedule_codes:
            period_match = False
        time_match = schedule_codes == {None}
    else:
        daily_time_matches = [_match_opening_hours(space, start_time, end_time, day, admin_rules) for day in activity_days]
        time_match = False if False in daily_time_matches else (True if True in daily_time_matches else None)
        closed_weekday = any(_is_closed_operating_weekday(space, day) for day in activity_days)
        holiday_days = list(activity_days)
        if first_day and last_day and end_time and start_time and end_time <= start_time:
            holiday_days.append(last_day + timedelta(days=1))
        closed_holiday = any(isinstance(day, date) and is_closed_holiday(space, day) for day in holiday_days)
    late_night = bool(end_time and end_time >= "22:00")
    time_details = {
        "space_operation_period_type": getattr(space, "operation_period_type", None) or admin_rules.get("operation_period_type"),
        "space_operation_start_date": str(getattr(space, "operation_start_date", None) or admin_rules.get("operation_start_date") or "") or None,
        "space_operation_end_date": str(getattr(space, "operation_end_date", None) or admin_rules.get("operation_end_date") or "") or None,
        "event_activity_date": activity_date,
        "event_activity_end_date": activity_end_date,
        "event_start_time": start_time,
        "event_end_time": end_time,
    }
    schedule_exception_kind = "SPACE_CLOSED_HOLIDAY" if closed_holiday else "SPACE_CLOSED_WEEKDAY" if closed_weekday else "SPACE_OUTSIDE_OPERATING_HOURS" if time_match is False else None
    if period_match is not False and schedule_exception_kind is not None and approved_schedule_exception == schedule_exception_kind:
        items.append(_status_item(9, "운영 시간 (공간 + 이벤트)", "시간 리스크 / E3", "PASS", "공간 제공자가 현재 모임의 일정 예외를 명시적으로 승인했습니다.", {**time_details, "period_matched": period_match, "time_matched": time_match, "schedule_exception_kind": approved_schedule_exception}))
    elif closed_holiday:
        items.append(_status_item(9, "운영 시간 (공간 + 이벤트)", "시간 리스크 / E3", "FAIL", "이벤트 날짜가 공휴일 휴무일이어서 공간 제공자의 명시적 예외 승인을 위한 함께 조정이 필요합니다.", {**time_details, "force_min_level": "GENERAL_DELIBERATION", "period_matched": period_match, "time_matched": False, "schedule_exception_kind": "SPACE_CLOSED_HOLIDAY"}))
    elif closed_weekday:
        items.append(_status_item(9, "운영 시간 (공간 + 이벤트)", "시간 리스크 / E3", "FAIL", "이벤트 날짜가 정기 미운영 요일이어서 함께 조정이 필요합니다.", {**time_details, "force_min_level": "GENERAL_DELIBERATION", "period_matched": period_match, "time_matched": False, "operating_weekday_enabled": False, "schedule_exception_kind": "SPACE_CLOSED_WEEKDAY"}))
    elif period_match is False:
        items.append(_status_item(9, "운영 시간 (공간 + 이벤트)", "시간 리스크 / E3", "WARN", "이벤트 날짜가 공간 운영 기간을 벗어나 간단 조정이 필요합니다.", {**time_details, "force_min_level": "LIGHT_DELIBERATION", "period_matched": False, "time_matched": time_match}))
    elif time_match is False:
        items.append(_status_item(9, "운영 시간 (공간 + 이벤트)", "시간 리스크 / E3", "WARN", "이벤트 시간이 공간 운영 시간을 벗어나 간단 조정이 필요합니다.", {**time_details, "force_min_level": "LIGHT_DELIBERATION", "period_matched": period_match, "time_matched": False, "operating_weekday_enabled": True, "schedule_exception_kind": "SPACE_OUTSIDE_OPERATING_HOURS"}))
    elif late_night:
        items.append(_status_item(9, "운영 시간 (공간 + 이벤트)", "시간 리스크 / E3", "WARN", "야간 사용에 대한 확인이 필요합니다.", {**time_details, "force_min_level": "LIGHT_DELIBERATION", "period_matched": period_match, "time_matched": time_match}))
    else:
        items.append(_status_item(9, "운영 시간 (공간 + 이벤트)", "시간 리스크 / E3", "PASS", "운영 시간 조건이 기준 범위 내입니다.", {**time_details, "period_matched": period_match, "time_matched": time_match}))

    # Wording alone cannot establish a semantic conflict with the space goals.
    if outcome_text and not _contains_any(_text([activity_text]), tuple([token for token in outcome_text.split() if len(token) >= 2])):
        items.append(_status_item(10, "공간 목적 확인", "Outcome Layer", "WARN", OUTCOME_REVIEW_REASON))
    else:
        items.append(_status_item(10, "공간 목적 확인", "Outcome Layer", "PASS", "활동 목표와 공간 아웃컴이 정합합니다."))

    # 11. 기타 항목 -> 정책표: WARN(△) 또는 FAIL
    special_text = _text([special_requests])
    if _contains_any(special_text, ("예외", "면제", "규칙 무시", "강행", "민감", "위반", "대규모", "심야")):
        items.append(_status_item(11, "기타 항목", "제안자 기타 특별 요청", "FAIL", "특별 요청 영향도가 높아 추가 숙의 검토가 필요합니다."))
    elif _contains_any(special_text, ("특별 허가", "특별요청", "추가 요청")):
        items.append(_status_item(11, "기타 항목", "제안자 기타 특별 요청", "WARN", "특별 요청에 대한 운영 확인이 필요합니다."))
    else:
        items.append(_status_item(11, "기타 항목", "제안자 기타 특별 요청", "PASS", "추가 확인이 필요한 특별 요청이 없습니다."))

    # 12. 운영 승인 방법: 공간 등록자가 선택한 승인 정책은 이벤트 조건이 자동허가권이어도 최소 조정 단계를 강제한다.
    approval_method = _space_approval_method(space, admin_rules)
    if approval_method == "CONDITIONAL_CHECK":
        items.append(
            _status_item(
                12,
                "운영 승인 방법 (공간)",
                "공간 운영 승인 정책 / S5",
                "WARN",
                "공간 운영 승인 방법이 조건부 확인 필요로 설정되어 간단 조정이 필요합니다.",
                {"approval_method": approval_method, "force_min_level": "LIGHT_DELIBERATION"},
            )
        )
    elif approval_method == "DELIBERATION_REQUIRED":
        items.append(
            _status_item(
                12,
                "운영 승인 방법 (공간)",
                "공간 운영 승인 정책 / S5",
                "FAIL",
                "공간 운영 승인 방법이 조정 필요로 설정되어 함께 조정이 필요합니다.",
                {"approval_method": approval_method, "force_min_level": "GENERAL_DELIBERATION"},
            )
        )
    elif approval_method == "IMMEDIATE":
        items.append(_status_item(12, "운영 승인 방법 (공간)", "공간 운영 승인 정책 / S5", "PASS", "바로 진행 가능한 공간 운영 승인 방법입니다.", {"approval_method": approval_method}))

    # Persist the evidence used by this assessment. Historical records without it
    # retain null values; current rules must not replace the rule snapshot they used.
    activity_description = _join_values(str(title or ""), ", ".join(_string_items(categories)), str(purpose or ""))
    noise_context = _text([getattr(space, "land_use_type", ""), getattr(space, "neighbor_sensitivity", ""), getattr(space, "address", ""), rules_text])
    noise_context_keywords = [word for word in ("residential", "주거", "민감", "quiet", "정숙") if word in noise_context]
    food_check_type = "ALCOHOL_CONFLICT" if alcohol_restricted and alcohol_requested else "FOOD_CONFLICT" if food_restricted and food_requested else "RISK_REVIEW"
    evidence_by_sequence = {
        1: {"has_responsible_operator": has_steward, "has_shared_operations": shared_ops},
        2: {"event_activity": activity_description, "matched_keywords": [word for word in ("공연", "파티", "축제", "라이브", "마켓") if word in activity_text]},
        3: {"event_activity": _join_values(activity_description, str(special_requests)), "matched_keywords": [word for word in ("정치", "종교", "선거", "집회", "시위", "갈등") if word in full_text]},
        5: {"space_allowed_decibel": admin_rules.get("allowed_decibel"), "space_noise_context": noise_context_keywords, "event_noise_level": _join_values(str(noise_level), activity_description)},
        6: {"restricted_equipment": restricted_equipment_items, "event_equipment": event_equipment_items or ([special_requests] if special_requests else []), "matched_restricted_equipment": restricted_matches},
        7: {"space_alcohol_policy": alcohol_rule_text or None, "space_food_policy": food_rule_text or None, "event_alcohol_policy": alcohol_policy, "event_food_policy": food_policy, "food_check_type": food_check_type},
        8: {"event_participation": _join_values(str(participation_mode), str(title or ""), str(special_requests))},
        9: {"space_operation_hours": _requested_operating_hours(space, activity_date, admin_rules)},
        10: {"space_outcome": outcome_text or None, "event_activity": activity_description},
        11: {"event_special_requests": special_requests, "matched_keywords": [word for word in ("예외", "면제", "규칙 무시", "강행", "민감", "위반", "대규모", "심야", "특별 허가", "특별요청", "추가 요청") if word in special_text]},
    }
    for item in items:
        if item["status"] in {"WARN", "FAIL"}:
            item["details"] = {**evidence_by_sequence.get(item["sequence"], {}), **item["details"]}

    mismatch_items = [item for item in items if item["status"] != "PASS"]
    if str(food_policy).strip() == "음식 조리":
        # Meal permission never grants cooking permission. A provider must
        # review this application's cooking conditions even with only one mismatch.
        for item in mismatch_items:
            if item["sequence"] == 7:
                item["details"].update(force_min_level="LIGHT_DELIBERATION", cooking_approval_required=True)
    warn_items = [item for item in items if item["status"] == "WARN"]
    fail_items = [item for item in items if item["status"] == "FAIL"]
    mismatch_count = len(mismatch_items)
    force_light = any(
        isinstance(item.get("details"), dict)
        and item["details"].get("force_min_level") == "LIGHT_DELIBERATION"
        for item in mismatch_items
    )
    force_general = any(
        isinstance(item.get("details"), dict)
        and item["details"].get("force_min_level") == "GENERAL_DELIBERATION"
        for item in mismatch_items
    )
    if force_general:
        review_status = "GENERAL_DELIBERATION"
        event_status = "need_deliberation"
        review_message = "함께 조정 필요"
    elif mismatch_count <= 2 and not force_light:
        review_status = "AUTO_PASS"
        event_status = "risk_completed"
        review_message = "문제 없음"
    elif mismatch_count <= 5:
        review_status = "LIGHT_DELIBERATION"
        event_status = "light_deliberation_required"
        review_message = "간단 조정 필요"
    else:
        review_status = "GENERAL_DELIBERATION"
        event_status = "need_deliberation"
        review_message = "함께 조정 필요"

    return {
        "items": items,
        "mismatch_count": mismatch_count,
        "matched_count": len(items) - mismatch_count,
        "warn_count": len(warn_items),
        "fail_count": len(fail_items),
        "review_result": {
            "status": review_status,
            "event_status": event_status,
            "message": review_message,
            "thresholds": {"auto_pass_max": 2, "light_deliberation_max": 5},
        },
    }
