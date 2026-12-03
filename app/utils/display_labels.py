from copy import deepcopy
from typing import Any


ROLE_LABELS: dict[str, str] = {
    "space_manager": "공간 관리자",
    "event_host": "이벤트 제안자",
    "peer_group_creator": "피어그룹 생성자",
    "peer_group_admin": "피어그룹 관리자",
    "peer_group_member": "피어그룹 멤버",
}

ACTION_LABELS: dict[str, str] = {
    "event_propose": "이벤트 제안",
    "event_join": "이벤트 참여",
    "issue_report": "이슈 제보",
    "peer_opinion_submit": "피어 의견 제출",
    "evidence_submit": "증빙 제출",
    "light_review_feedback": "경량숙의 조정",
    "peer_group_manage": "피어그룹 관리",
    "rule_review_decide": "규칙 조정 승인",
    "event_runtime_operate": "이벤트 운영",
}

EQUIPMENT_LABELS: dict[str, str] = {
    "projector": "빔 프로젝터",
    "beam_projector": "빔 프로젝터",
    "beamer": "빔 프로젝터",
    "wireless_mic": "무선 마이크",
    "wireless_microphone": "무선 마이크",
    "mic": "마이크",
    "microphone": "마이크",
    "speaker": "스피커",
    "speakers": "스피커",
    "large_speaker": "대형 스피커",
    "large_stage_sound": "대형 무대 음향",
    "amplifier": "앰프",
    "amp": "앰프",
    "high_power_amplifier": "고출력 앰프",
    "monitor": "모니터",
    "whiteboard": "화이트보드",
    "table": "테이블",
    "chair": "의자",
    "chairs": "의자",
}

# API/DB의 코드값은 내부 판정에 유지하고, 화면 응답에서만 사람이 읽을 수 있는 값으로
# 정규화한다. 코드값 자체를 번역하면 후속 정책 판정과 FE의 상태 분기가 깨질 수 있다.
RULE_VALUE_LABELS: dict[str, str] = {
    "ALWAYS": "상시",
    "SPECIFIC": "특정 기간",
    "IMMEDIATE": "자동 승인",
    "CONDITIONAL_CHECK": "조건부 확인",
    "DELIBERATION_REQUIRED": "숙의 필요",
    "LIGHT_DELIBERATION": "간단 조정",
    "GENERAL_DELIBERATION": "함께 조정",
    "AUTO_PASS": "자동 승인",
    "FREE_ENTRY": "자유 출입",
    "SEPARATE_NOTICE": "별도 출입 공지",
    "NO_FOOD_DRINK": "음식 및 음료 반입 금지",
    "LIGHT_SNACKS_ALLOWED": "간단한 다과 허용",
    "MEALS_ALLOWED": "간단한 다과·식사 허용",
    "NO_ALCOHOL": "음주 금지",
    "LIMITED_ALCOHOL": "제한적 음주 허용",
    "ALCOHOL_ALLOWED": "음주 허용",
    "NONE": "없음",
}

RULE_LIST_LABEL_KEYS = {
    "restricted_equipment",
    "restricted_devices",
    "restricted_device_types",
    "usage_restricted_devices",
    "restricted_equipment_types",
    "restricted_devices_tags",
    "provided_equipment",
    "equipment",
}


def display_label(value: Any, labels: dict[str, str]) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return value
    return labels.get(text, labels.get(text.lower(), text))


def display_label_list(values: Any, labels: dict[str, str]) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        return [label for label in [display_label(values, labels)] if isinstance(label, str) and label.strip()]
    if isinstance(values, dict):
        values = values.values()
    if isinstance(values, (list, tuple, set)):
        return [
            label
            for item in values
            if isinstance((label := display_label(item, labels)), str) and label.strip()
        ]
    label = display_label(values, labels)
    return [label] if isinstance(label, str) and label.strip() else []


def display_rule_value(value: Any) -> Any:
    """Return a Korean display value for known rule codes without mutating raw data."""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return value
        return EQUIPMENT_LABELS.get(
            text,
            EQUIPMENT_LABELS.get(text.lower(), RULE_VALUE_LABELS.get(text.upper(), text)),
        )
    if isinstance(value, list):
        return [display_rule_value(item) for item in value]
    if isinstance(value, tuple):
        return [display_rule_value(item) for item in value]
    if isinstance(value, set):
        return [display_rule_value(item) for item in value]
    return value


def normalize_rule_display_values(value: Any, *, map_plain_list: bool = False) -> Any:
    """Known FE/API code values are converted to Korean display labels.

    Custom Korean/free-text entries are preserved as-is.
    """
    if isinstance(value, list):
        if map_plain_list:
            return display_label_list(value, EQUIPMENT_LABELS)
        return [normalize_rule_display_values(item, map_plain_list=map_plain_list) if isinstance(item, dict) else item for item in value]
    if isinstance(value, tuple):
        return normalize_rule_display_values(list(value), map_plain_list=map_plain_list)
    if isinstance(value, dict):
        normalized = deepcopy(value)
        for key, item in list(normalized.items()):
            if key in RULE_LIST_LABEL_KEYS:
                normalized[key] = display_label_list(item, EQUIPMENT_LABELS)
            else:
                normalized[key] = normalize_rule_display_values(item, map_plain_list=False)
        return normalized
    if map_plain_list:
        return display_label(value, EQUIPMENT_LABELS)
    return value
