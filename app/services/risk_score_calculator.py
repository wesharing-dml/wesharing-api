"""
내부 리스크 스코어 계산 (정책 명세서 2.3 기준).

- Risk Score = Space Risk(0-50) + Event Risk(0-50) = 0-100
- Space Risk: S1 위치·접근성, S2 구조·설비, S3 수용, S4 운영·이력, S5 접근·운영 복잡도
- Event Risk: E1 활동 강도, E2 규모·장비, E3 시간·지속, E4 참여자 구성, E5 공간/규칙 충돌

현재 API가 아직 정책표의 입력값을 모두 직접 받지 않기 때문에,
이벤트 일부 항목은 title/categories/purpose/time_slots에서 보수적으로 추론한다.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

_TIME_SLOT_PATTERN = re.compile(r"(\d{1,2}):(\d{2})\s*[~\-]\s*(\d{1,2}):(\d{2})", re.I)

_S1_LOW_KEYWORDS = ("상업", "업무", "오피스", "상가", "역세권", "유동인구", "번화가")
_S1_MEDIUM_KEYWORDS = ("혼합", "생활권", "주상복합", "복합", "주거상업")
_S1_HIGH_KEYWORDS = ("주택가", "주거", "학교", "어린이집", "병원", "돌봄", "요양", "조용한 골목", "민감")

_E1_LOW_KEYWORDS = ("회의", "강연", "전시", "독서", "세미나", "포럼", "설명회")
_E1_MEDIUM_KEYWORDS = ("워크숍", "교육", "토론", "클래스", "수업", "스터디")
_E1_HIGH_KEYWORDS = ("공연", "파티", "마켓", "축제", "라이브", "디제잉", "콘서트")

_E2_MEDIUM_EQUIPMENT_KEYWORDS = ("마이크", "스피커", "음향", "앰프")
_E2_HIGH_EQUIPMENT_KEYWORDS = ("대형 음향", "조명 장비", "무대", "stage", "라인어레이", "서브우퍼")

_E4_MEDIUM_KEYWORDS = ("초대", "초청", "invite", "invitation", "신청")
_E4_HIGH_KEYWORDS = ("공개", "오픈", "누구나", "외부 방문", "외부참여", "public", "walk-in")

_E5_NOISE_MEDIUM_KEYWORDS = ("음악", "확성기", "마이크", "스피커")
_E5_NOISE_HIGH_KEYWORDS = ("라이브", "공연", "밴드", "디제잉", "큰 음향", "콘서트")
_E5_FOOD_MEDIUM_KEYWORDS = ("다과", "간식", "간단한 음식", "케이터링")
_E5_FOOD_HIGH_KEYWORDS = ("조리", "판매", "바베큐", "푸드", "취사", "요리")
_E5_ALCOHOL_MEDIUM_KEYWORDS = ("와인", "맥주", "주류", "건배")
_E5_ALCOHOL_HIGH_KEYWORDS = ("음주", "술파티", "주점", "칵테일", "드링킹")

_QUIET_RULE_KEYWORDS = ("조용", "정숙", "noise", "quiet", "소음", "데시벨")
_FOOD_RULE_KEYWORDS = ("음식", "식음료", "푸드", "food", "취사", "요리")
_ALCOHOL_RULE_KEYWORDS = ("음주", "주류", "alcohol", "술")
_STRICT_RULE_KEYWORDS = ("금지", "제한", "불가", "숙의", "승인", "허용")
_PRIORITY_RULE_KEYWORDS = ("우선", "priority", "회원 우선", "기관 우선")
_RESTRICTIVE_ALCOHOL_RULE_KEYWORDS = ("음주 금지", "주류 금지", "알코올 금지", "음주 불가", "주류 불가", "음주 제한", "주류 제한", "조건부 음주", "반입 금지", "no alcohol", "alcohol prohibited")
_RESTRICTIVE_FOOD_RULE_KEYWORDS = ("음식 금지", "식음료 금지", "음식물 반입 금지", "취식 금지", "취사 불가", "조리 금지", "반입 금지", "no food")


def _safe_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _flatten_text_parts(values: Iterable[Any]) -> str:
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
                elif isinstance(item, list):
                    for sub_item in item:
                        if isinstance(sub_item, str) and sub_item.strip():
                            parts.append(sub_item.strip())
    return " ".join(parts)


def _event_text(event_data: Dict[str, Any]) -> str:
    return _flatten_text_parts(
        [
            event_data.get("title"),
            event_data.get("purpose"),
            event_data.get("categories") or [],
            event_data.get("equipment_types") or [],
            event_data.get("participation_mode"),
            event_data.get("noise_level"),
            event_data.get("food_policy"),
            event_data.get("alcohol_policy"),
        ]
    ).lower()


def _admin_rules(space: Any) -> Dict[str, Any]:
    rule_sets = [
        rule_set
        for rule_set in (getattr(space, "space_rule_sets", None) or [])
        if getattr(rule_set, "deleted_at", None) is None
    ]
    active_rule_set = next((rule_set for rule_set in rule_sets if getattr(rule_set, "is_active", False)), None)
    fallback_rule_set = active_rule_set or (rule_sets[0] if rule_sets else None)
    if fallback_rule_set is not None:
        admin_rules = getattr(fallback_rule_set, "admin_rules", None)
        return admin_rules if isinstance(admin_rules, dict) else {}
    return {}


def _space_norms_content(space: Any) -> List[str]:
    try:
        norms = getattr(space, "norms", None) or []
        if callable(norms):
            norms = norms()
        if isinstance(norms, list):
            return [str(norm) for norm in norms if norm]
    except Exception:
        pass
    return []


def _space_rules_text(space: Any) -> str:
    return _flatten_text_parts(
        [
            _admin_rules(space),
            getattr(space, "noise_settings", None),
            getattr(space, "management_settings", None),
            getattr(space, "pricing_settings", None),
            getattr(space, "operation_schedule", None),
            _space_norms_content(space),
            getattr(space, "approval_conditions_keywords", None),
        ]
    ).lower()


def _parse_time_slot(slot: str) -> tuple[Optional[int], Optional[int], Optional[int]]:
    match = _TIME_SLOT_PATTERN.search(slot)
    if not match:
        return None, None, None
    try:
        start_hour, start_minute, end_hour, end_minute = map(int, match.groups())
        start_total = start_hour * 60 + start_minute
        end_total = end_hour * 60 + end_minute
        if end_total <= start_total:
            end_total += 24 * 60
        duration_minutes = end_total - start_total
        return start_hour, end_total // 60, duration_minutes
    except ValueError:
        return None, None, None


def _max_event_end_hour(time_slots: Optional[List[str]]) -> Optional[int]:
    max_end_hour: Optional[int] = None
    for slot in time_slots or []:
        if not isinstance(slot, str):
            continue
        _start_hour, end_hour, _duration_minutes = _parse_time_slot(slot)
        if end_hour is not None:
            normalized = end_hour % 24
            max_end_hour = normalized if max_end_hour is None else max(max_end_hour, normalized)
    return max_end_hour


def _total_duration_hours(time_slots: Optional[List[str]]) -> float:
    total_minutes = 0
    for slot in time_slots or []:
        if not isinstance(slot, str):
            continue
        _start_hour, _end_hour, duration_minutes = _parse_time_slot(slot)
        if duration_minutes is None:
            total_minutes += 60
        else:
            total_minutes += duration_minutes
    return total_minutes / 60 if total_minutes else 0.0


def _score_by_keywords(text: str, *, low: tuple[str, ...], medium: tuple[str, ...], high: tuple[str, ...], default: float) -> float:
    if any(keyword in text for keyword in high):
        return 3.0 if default == 0 else default + 2  # unused fallback, kept for readability
    if any(keyword in text for keyword in medium):
        return default
    if any(keyword in text for keyword in low):
        return max(default - 1, 0)
    return default


def _space_risk_s1(space: Any) -> float:
    land_use_type = _safe_text(getattr(space, "land_use_type", None)).upper()
    neighbor_sensitivity = _safe_text(getattr(space, "neighbor_sensitivity", None)).upper()
    text = _flatten_text_parts(
        [
            getattr(space, "address", None),
            getattr(space, "memory_narrative", None),
            getattr(space, "space_type_description", None),
            getattr(space, "outcome_affordances", None),
        ]
    )

    if land_use_type == "RESIDENTIAL_SENSITIVE" or neighbor_sensitivity == "HIGH" or any(keyword in text for keyword in _S1_HIGH_KEYWORDS):
        return 12.0
    if land_use_type == "MIXED" or neighbor_sensitivity == "MEDIUM" or any(keyword in text for keyword in _S1_MEDIUM_KEYWORDS):
        return 6.0
    if land_use_type in {"COMMERCIAL", "BUSINESS"} or neighbor_sensitivity == "LOW" or any(keyword in text for keyword in _S1_LOW_KEYWORDS):
        return 2.0
    return 6.0 if text else 2.0


def _space_risk_s2(space: Any) -> float:
    space_type = _flatten_text_parts([getattr(space, "space_type", None), getattr(space, "space_type_description", None)]).lower()
    safety_level = _safe_text(getattr(space, "safety_equipment_level", None)).upper()
    building_condition = _safe_text(getattr(space, "building_condition", None)).upper()
    fire_level = _safe_text(getattr(space, "fire_ventilation_level", None)).upper()

    if any(keyword in space_type for keyword in ("옥상", "루프탑", "야외", "meanwhile", "임시")) or safety_level == "LOW":
        return 12.0
    if any(keyword in space_type for keyword in ("복층", "반개방", "복잡")) or safety_level == "BASIC" or building_condition == "OLD" or fire_level == "NORMAL":
        return 6.0
    if "실내" in space_type or safety_level == "FULL" or fire_level == "GOOD":
        return 2.0
    return 6.0


def _space_risk_s3(space: Any) -> float:
    max_capacity = getattr(space, "max_capacity", None)
    if max_capacity is None:
        return 5.0
    if max_capacity <= 20:
        return 2.0
    if max_capacity <= 50:
        return 5.0
    return 8.0


def _space_risk_s4(space: Any) -> float:
    owner_type = _safe_text(getattr(space, "owner_type", None))
    complaints = int(getattr(space, "complaint_count_in_12m", None) or 0)
    incidents = int(getattr(space, "incident_count_in_12m", None) or 0)
    management_text = _flatten_text_parts(
        [
            getattr(space, "management_settings", None),
            getattr(space, "operation_schedule", None),
            getattr(space, "safety_info", None),
        ]
    ).lower()
    has_steward = "steward" in management_text or "스튜어드" in management_text
    has_cleanup_plan = any(keyword in management_text for keyword in ("체크리스트", "정리", "청소", "관리 담당", "장비 관리"))

    if owner_type in {"불명확", "미상", "unknown"} or incidents >= 1 or complaints >= 3:
        return 8.0
    if owner_type == "공동소유" or complaints >= 1 or "조건부" in management_text or not has_cleanup_plan:
        return 6.0
    if owner_type in {"공공", "민간"} and (has_steward or has_cleanup_plan):
        return 2.0
    return 6.0


def _space_risk_s5(space: Any) -> float:
    access_type = _safe_text(getattr(space, "access_type", None)).lower()
    entry_method = _safe_text(getattr(space, "entry_method", None)).upper()
    approval_method = _safe_text(getattr(space, "approval_method", None)).upper()
    rules_text = _space_rules_text(space)
    admin_rules = _admin_rules(space)
    rule_count = len(admin_rules)
    has_priority = any(keyword in rules_text for keyword in _PRIORITY_RULE_KEYWORDS)
    strict_rule_hits = sum(1 for keyword in _STRICT_RULE_KEYWORDS if keyword in rules_text)

    if access_type == "gated" or approval_method == "DELIBERATION_REQUIRED":
        return 10.0
    if has_priority and strict_rule_hits >= 2:
        return 10.0
    if access_type == "request-only" or entry_method == "SEPARATE_NOTICE" or approval_method == "CONDITIONAL_CHECK":
        return 5.0
    if has_priority or rule_count >= 4 or strict_rule_hits >= 1:
        return 5.0
    if entry_method == "FREE_ENTRY" or approval_method == "IMMEDIATE":
        return 0.0
    return 5.0 if rules_text else 0.0


def _space_risk_total(space: Any) -> tuple[float, Dict[str, float]]:
    s1 = _space_risk_s1(space)
    s2 = _space_risk_s2(space)
    s3 = _space_risk_s3(space)
    s4 = _space_risk_s4(space)
    s5 = _space_risk_s5(space)
    return min(50.0, s1 + s2 + s3 + s4 + s5), {
        "S1_location_access": round(s1, 1),
        "S2_structure_safety": round(s2, 1),
        "S3_capacity": round(s3, 1),
        "S4_operation_history": round(s4, 1),
        "S5_operation_complexity": round(s5, 1),
    }


def _event_risk_e1(event_data: Dict[str, Any]) -> float:
    text = _event_text(event_data)
    if any(keyword in text for keyword in _E1_HIGH_KEYWORDS):
        return 10.0
    if any(keyword in text for keyword in _E1_MEDIUM_KEYWORDS):
        return 6.0
    return 2.0


def _event_risk_e2_participants(expected_participants: int) -> float:
    if expected_participants <= 20:
        return 1.0
    if expected_participants <= 50:
        return 3.0
    return 5.0


def _event_risk_e2_equipment(event_data: Dict[str, Any]) -> float:
    equipment_types = _flatten_text_parts([event_data.get("equipment_types") or []]).lower()
    text = f"{equipment_types} {_event_text(event_data)}"
    if any(keyword in text for keyword in _E2_HIGH_EQUIPMENT_KEYWORDS):
        return 5.0
    if any(keyword in text for keyword in _E2_MEDIUM_EQUIPMENT_KEYWORDS):
        return 3.0
    return 0.0


def _event_risk_e3_time_slots(time_slots: Optional[List[str]]) -> float:
    max_end_hour = _max_event_end_hour(time_slots)
    if max_end_hour is None:
        return 1.0
    if max_end_hour >= 22 or max_end_hour < 6:
        return 7.0
    if max_end_hour >= 18:
        return 4.0
    return 1.0


def _event_risk_e3_time(event_data: Dict[str, Any]) -> float:
    start_time = _safe_text(event_data.get("start_time"))
    end_time = _safe_text(event_data.get("end_time"))
    if start_time and end_time:
        slot = f"{start_time}~{end_time}"
        return _event_risk_e3_time_slots([slot])
    return _event_risk_e3_time_slots(event_data.get("time_slots"))


def _event_risk_e3_duration(time_slots: Optional[List[str]]) -> float:
    duration_hours = _total_duration_hours(time_slots)
    if duration_hours <= 0:
        return 0.0
    if duration_hours <= 3:
        return 0.0
    if duration_hours <= 6:
        return 2.0
    return 3.0


def _event_risk_e3_duration_from_event(event_data: Dict[str, Any]) -> float:
    start_time = _safe_text(event_data.get("start_time"))
    end_time = _safe_text(event_data.get("end_time"))
    if start_time and end_time:
        slot = f"{start_time}~{end_time}"
        return _event_risk_e3_duration([slot])
    return _event_risk_e3_duration(event_data.get("time_slots"))


def _event_risk_e4(event_data: Dict[str, Any]) -> float:
    participation_mode = _safe_text(event_data.get("participation_mode")).lower()
    if participation_mode:
        if any(keyword in participation_mode for keyword in ("공개", "외부", "public", "open")):
            return 10.0
        if any(keyword in participation_mode for keyword in ("초대", "invite", "invitation")):
            return 6.0
        return 2.0
    text = _event_text(event_data)
    if any(keyword in text for keyword in _E4_HIGH_KEYWORDS):
        return 10.0
    if any(keyword in text for keyword in _E4_MEDIUM_KEYWORDS):
        return 6.0
    return 2.0


def _event_risk_e5_noise(event_data: Dict[str, Any]) -> float:
    noise_level = _safe_text(event_data.get("noise_level")).lower()
    if noise_level:
        if "라이브" in noise_level or "공연" in noise_level:
            return 4.0
        if "음악" in noise_level:
            return 2.0
        return 1.0
    text = _event_text(event_data)
    if any(keyword in text for keyword in _E5_NOISE_HIGH_KEYWORDS):
        return 4.0
    if any(keyword in text for keyword in _E5_NOISE_MEDIUM_KEYWORDS):
        return 2.0
    return 1.0


def _event_risk_e5_food(event_data: Dict[str, Any]) -> float:
    food_policy = _safe_text(event_data.get("food_policy")).lower()
    if food_policy:
        if "조리" in food_policy:
            return 3.0
        if "다과" in food_policy or "간단" in food_policy:
            return 1.0
        return 0.0
    text = _event_text(event_data)
    if any(keyword in text for keyword in _E5_FOOD_HIGH_KEYWORDS):
        return 3.0
    if any(keyword in text for keyword in _E5_FOOD_MEDIUM_KEYWORDS):
        return 1.0
    return 0.0


def _event_risk_e5_alcohol(event_data: Dict[str, Any]) -> float:
    alcohol_policy = _safe_text(event_data.get("alcohol_policy")).lower()
    if alcohol_policy:
        if alcohol_policy in {"있음", "음주", "음주 중심"} or "있음" in alcohol_policy:
            return 3.0
        if "제한" in alcohol_policy:
            return 1.0
        return 0.0
    text = _event_text(event_data)
    if any(keyword in text for keyword in _E5_ALCOHOL_HIGH_KEYWORDS):
        return 3.0
    if any(keyword in text for keyword in _E5_ALCOHOL_MEDIUM_KEYWORDS):
        return 1.0
    return 0.0


def _event_rule_conflicts(space: Any, event_data: Dict[str, Any]) -> List[str]:
    event_text = _event_text(event_data)
    rules_text = _space_rules_text(space)
    admin_rules = _admin_rules(space)
    food_rule_text = _flatten_text_parts(
        [
            admin_rules.get("food_policy"),
            admin_rules.get("food"),
            admin_rules.get("food_beverage_cost"),
        ]
    ).lower()
    food_policy_code = str(admin_rules.get("food_policy_code") or admin_rules.get("foodPolicyCode") or "").strip().upper()
    alcohol_rule_text = _flatten_text_parts(
        [
            admin_rules.get("alcohol_policy"),
            admin_rules.get("alcohol"),
            admin_rules.get("alcohol_rules"),
        ]
    ).lower()
    alcohol_policy_code = str(admin_rules.get("alcohol_policy_code") or admin_rules.get("alcoholPolicyCode") or "").strip().upper()
    conflicts: list[str] = []

    if any(keyword in rules_text for keyword in _QUIET_RULE_KEYWORDS) and (
        any(keyword in event_text for keyword in _E5_NOISE_MEDIUM_KEYWORDS)
        or any(keyword in event_text for keyword in _E5_NOISE_HIGH_KEYWORDS)
    ):
        conflicts.append("공간의 소음 제한 규칙과 이벤트 성격이 충돌합니다.")
    food_rule_source = food_rule_text or (
        rules_text if any(keyword in rules_text for keyword in _FOOD_RULE_KEYWORDS) else ""
    )
    food_rule_is_restrictive = food_policy_code == "NO_FOOD_DRINK" or any(
        keyword in food_rule_source for keyword in _RESTRICTIVE_FOOD_RULE_KEYWORDS
    )
    if food_rule_is_restrictive and (
        any(keyword in event_text for keyword in _E5_FOOD_MEDIUM_KEYWORDS)
        or any(keyword in event_text for keyword in _E5_FOOD_HIGH_KEYWORDS)
    ):
        conflicts.append("공간의 식음료/취사 규칙과 이벤트 계획이 충돌합니다.")
    alcohol_rule_source = alcohol_rule_text or (
        rules_text if any(keyword in rules_text for keyword in _ALCOHOL_RULE_KEYWORDS) else ""
    )
    alcohol_rule_is_restrictive = alcohol_policy_code == "NO_ALCOHOL" or any(keyword in alcohol_rule_source for keyword in _RESTRICTIVE_ALCOHOL_RULE_KEYWORDS) or (
        any(keyword in alcohol_rule_source for keyword in _ALCOHOL_RULE_KEYWORDS)
        and any(keyword in alcohol_rule_source for keyword in ("금지", "제한", "불가", "조건부", "승인"))
    )
    if alcohol_rule_is_restrictive and (
        any(keyword in event_text for keyword in _E5_ALCOHOL_MEDIUM_KEYWORDS)
        or any(keyword in event_text for keyword in _E5_ALCOHOL_HIGH_KEYWORDS)
    ):
        conflicts.append("공간의 음주 제한 규칙과 이벤트 계획이 충돌합니다.")
    return conflicts


def _event_risk_total(space: Any, event_data: Dict[str, Any]) -> tuple[float, Dict[str, Any]]:
    expected_participants = int(event_data.get("expected_participants") or 0)

    e1 = _event_risk_e1(event_data)
    e2_participants = _event_risk_e2_participants(expected_participants)
    e2_equipment = _event_risk_e2_equipment(event_data)
    e3_time = _event_risk_e3_time(event_data)
    e3_duration = _event_risk_e3_duration_from_event(event_data)
    e4 = _event_risk_e4(event_data)
    e5_noise = _event_risk_e5_noise(event_data)
    e5_food = _event_risk_e5_food(event_data)
    e5_alcohol = _event_risk_e5_alcohol(event_data)
    conflicts = _event_rule_conflicts(space, event_data)
    e5_rule_conflicts = min(4.0, len(conflicts) * 2.0)

    e2 = e2_participants + e2_equipment
    e3 = e3_time + e3_duration
    e5 = e5_noise + e5_food + e5_alcohol + e5_rule_conflicts
    total = min(50.0, e1 + e2 + e3 + e4 + e5)

    return total, {
        "E1_activity_intensity": round(e1, 1),
        "E2_scale_equipment": round(e2, 1),
        "E2_participants": round(e2_participants, 1),
        "E2_equipment": round(e2_equipment, 1),
        "E3_time_duration": round(e3, 1),
        "E3_time_band": round(e3_time, 1),
        "E3_duration": round(e3_duration, 1),
        "E4_participant_mix": round(e4, 1),
        "E5_space_rule_conflict": round(e5, 1),
        "E5_noise": round(e5_noise, 1),
        "E5_food": round(e5_food, 1),
        "E5_alcohol": round(e5_alcohol, 1),
        "E5_rule_conflicts": round(e5_rule_conflicts, 1),
        "rule_conflicts": conflicts,
    }


def _classify_risk(risk_score: float) -> tuple[str, str, str]:
    if risk_score <= 40:
        return "Low", "AUTO_APPROVE", "정책 기준 Low Risk입니다. 기본 규칙 확인 후 자동 승인 가능합니다."
    if risk_score <= 70:
        return "Medium", "AUTO_APPROVE", "정책 기준 Medium Risk입니다. 정책 체크 통과 시 결제 가능하며 보증은 선택입니다."
    return "High", "NEEDS_DELIBERATION", "정책 기준 High Risk입니다. Full Deliberation과 Civic Endorsement가 필요합니다."


def calculate_risk(event_data: Dict[str, Any], space: Any) -> Dict[str, Any]:
    """
    이벤트 제안 + 공간(및 규칙)으로 정책 기준 리스크 스코어 계산.

    Returns:
        risk_score: 0-100
        space_risk: 0-50
        event_risk: 0-50
        factors: { space: {...}, event: {...} }
        decision: AUTO_APPROVE | NEEDS_DELIBERATION
        risk_class: Low | Medium | High
    """
    space_risk, space_factors = _space_risk_total(space)
    event_risk, event_factors = _event_risk_total(space, event_data)
    risk_total = min(100.0, space_risk + event_risk)
    safety_score = round(100.0 - risk_total, 1)
    risk_class, decision, decision_message = _classify_risk(risk_total)

    return {
        "risk_score": round(risk_total, 1),
        "safety_score": safety_score,
        "risk_class": risk_class,
        "tier": risk_class,
        "space_risk": round(space_risk, 1),
        "event_risk": round(event_risk, 1),
        "factors": {
            "space": space_factors,
            "event": event_factors,
        },
        "decision": decision,
        "decision_message": decision_message,
        "status": "OK",
        "note": (
            "Policy-based risk calculator (v2.3). "
            "risk_score 0-40=Low, 41-70=Medium, 71-100=High. "
            "일부 이벤트 입력값은 현재 API 스키마 한계로 title/categories/purpose/time_slots에서 추론합니다."
        ),
    }
