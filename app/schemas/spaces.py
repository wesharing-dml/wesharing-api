from app.utils.enum_util import BaseEnum
from app.schemas.operating_history import OperatingDecisionFields
from typing import Optional, Dict, List, Any, Literal
from datetime import date, datetime
import json
from pydantic import Field, BaseModel, field_validator, model_validator, ConfigDict


_FEE_TYPE_CANONICAL_MAP = {
    "free": "무료",
    "무료": "무료",
    "무상": "무료",
    "paid": "유료",
    "유료": "유료",
    "charge": "유료",
    "charged": "유료",
    "donation": "기부",
    "donate": "기부",
    "기부": "기부",
}


NULL_STRING_LITERALS = {"null", "none", "undefined"}

FOOD_POLICY_CODE_VALUES = {
    "NO_FOOD_DRINK": "물/음료 포함 모든 음식 섭취 불가",
    "LIGHT_SNACKS_ALLOWED": "냄새가 나지 않는 음료 및 스낵 허용",
    "MEALS_ALLOWED": "간단한 다과·식사 허용 (현장 조리 제외)",
}

ALCOHOL_POLICY_CODE_VALUES = {
    "NO_ALCOHOL": "모든 음주 불가",
    "LIMITED_ALCOHOL": "제한적 음주 허용",
    "ALCOHOL_ALLOWED": "모든 음주 허용",
}


class WeeklyOperatingDay(BaseModel):
    weekday: int = Field(..., ge=0, le=6, description="0=Monday through 6=Sunday")
    enabled: bool = True
    start_time: Optional[str] = Field(None, description="HH:MM")
    end_time: Optional[str] = Field(None, description="HH:MM. Earlier/equal-to-start means next day")


class WeeklyOperatingScheduleRequest(BaseModel):
    timezone: Optional[str] = Field(None, description="IANA timezone. Omit to retain Asia/Seoul/default setting")
    period_type: Literal["ALWAYS", "SPECIFIC"] = "ALWAYS"
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    days: List[WeeklyOperatingDay] = Field(..., min_length=1)


class SpaceCalendarBlockRequest(BaseModel):
    entry_type: Literal["OWNER_BLOCK", "HOLIDAY"]
    calendar_date: date = Field(..., alias="date", description="Local calendar date. Both block types are all-day entries.")
    reason: Optional[str] = Field(None, max_length=1000)


class SpaceCalendarEntryResponse(BaseModel):
    id: int
    entry_type: Literal["BOOKING", "OWNER_BLOCK", "HOLIDAY"]
    start_at: datetime
    end_at: datetime
    is_active: bool
    event_id: Optional[int] = None
    reservation_type: Optional[str] = None
    reference_code: Optional[str] = None
    reason: Optional[str] = None


class SpaceCalendarListResponse(BaseModel):
    timezone: str
    entries: List[SpaceCalendarEntryResponse]


class SpaceOccupiedWindow(BaseModel):
    start_at: datetime
    end_at: datetime


class SpaceOccupiedWindowsResponse(BaseModel):
    timezone: str
    windows: List[SpaceOccupiedWindow]


class SpaceAvailabilityResponse(BaseModel):
    available: bool
    code: Optional[str] = None
    message: Optional[str] = None
    adjustment_available: bool = Field(False, description="점유·휴점과 달리 조정 절차로 검토할 수 있는 시간 조건인지 여부")
    adjustment_type: Optional[Literal["LIGHT_DELIBERATION", "GENERAL_DELIBERATION"]] = Field(None, description="조정 가능 시 필요한 조정 단계")
    timezone: str
    occupied_start_at: Optional[datetime] = Field(
        None,
        description="점유 충돌이 발생한 시작 시각. 공간 시간대 기준이며 예약자/이벤트 정보는 노출하지 않습니다.",
    )
    occupied_end_at: Optional[datetime] = Field(
        None,
        description="점유 충돌이 발생한 종료 시각. 공간 시간대 기준이며 예약자/이벤트 정보는 노출하지 않습니다.",
    )
    occupied_time_label: Optional[str] = Field(
        None,
        description="점유 충돌 시간 표시용 문자열 (예: 2026.08.25 10:00 ~ 2026.08.25 12:00).",
    )


def normalize_null_literals(value: Any) -> Any:
    """Convert client-sent null-like string literals to real JSON null/None."""
    if isinstance(value, str):
        stripped = value.strip()
        unquoted = stripped[1:-1].strip() if len(stripped) >= 2 and stripped[0] == stripped[-1] == '"' else stripped
        if unquoted.lower() in NULL_STRING_LITERALS:
            return None
        return value
    if isinstance(value, list):
        return [normalized for item in value if (normalized := normalize_null_literals(item)) is not None]
    if isinstance(value, dict):
        return {key: normalize_null_literals(item) for key, item in value.items()}
    return value


def _first_present_value(*values: Any) -> Any:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def normalize_coordinate_payload(data: Any) -> Any:
    """Accept common JSON and FormData coordinate shapes and normalize to coordinate.lat/lng."""
    if not isinstance(data, dict):
        return data

    payload = dict(data)
    coordinate = payload.get("coordinate")
    base_coordinate: dict[str, Any] = {}

    if isinstance(coordinate, dict):
        base_coordinate = dict(coordinate)
    elif isinstance(coordinate, str) and coordinate.strip():
        stripped = coordinate.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, dict):
                    base_coordinate = parsed
            except json.JSONDecodeError:
                pass

    lat = _first_present_value(
        base_coordinate.get("lat"),
        base_coordinate.get("latitude"),
        payload.get("lat"),
        payload.get("latitude"),
        payload.get("coordinate.lat"),
        payload.get("coordinate.latitude"),
        payload.get("coordinate[lat]"),
        payload.get("coordinate[latitude]"),
    )
    lng = _first_present_value(
        base_coordinate.get("lng"),
        base_coordinate.get("longitude"),
        payload.get("lng"),
        payload.get("longitude"),
        payload.get("coordinate.lng"),
        payload.get("coordinate.longitude"),
        payload.get("coordinate[lng]"),
        payload.get("coordinate[longitude]"),
    )

    if lat is None and lng is None:
        return payload

    normalized_coordinate = dict(base_coordinate)
    if lat is not None:
        normalized_coordinate["lat"] = lat
    if lng is not None:
        normalized_coordinate["lng"] = lng
    payload["coordinate"] = normalized_coordinate
    return payload


class GovernanceMode(BaseEnum):
    PEER_MODERATED = "PEER_MODERATED"  # 사용자들의 합의 또는 투표로 운영되는 공간
    ROTATING_CUSTODIANSHIP = "ROTATING_CUSTODIANSHIP"  # 정기적으로 관리자가 바뀌는 공간
    YOUTH_LED = "YOUTH_LED"  # 청년이나 청소년이 주도하는 공간
    AI_ASSISTED = "AI_ASSISTED"  # 인공지능이 일부 운영 또는 규칙을 보조하는 공간
    MICRO_JURY = "MICRO_JURY"  # 소규모 그룹이 특정 결정이나 예외 허가를 내림
    CARETAKER_ALLIANCE = "CARETAKER_ALLIANCE"  # 여러 이해관계자가 함께 관리하는 연합 방식


class CharacteristicCategory(BaseEnum):
    CARE_INVITING = "care-inviting"  # 청소, 관리, 수선과 같은 돌봄 행동을 유도하는 공간
    JOY_GENERATIVE = "joy-generative"  # 즐거움, 놀이, 창의적 행동을 촉진하는 공간
    QUIET_COEXISTENCE = "quiet-coexistence"  # 조용하고 침묵이 존중되는 공간으로, 자극이 적은 환경
    CO_HOLDING = "co-holding"  # 다양한 의견이나 사람들이 안전하게 공존할 수 있는 공간
    RITUAL_HOLDING = "ritual-holding"  # 반복적인 공동체 의례나 상징적 행위를 담을 수 있는 공간
    PERMISSION_FLEXIBLE = "permission-flexible"  # 사용 목적이 쉽게 바뀌거나 임시 활용이 가능한 공간
    THRESHOLD_SPACE = "threshold-space"  # 사적/공적, 정적/동적 경계 사이의 흐름을 담는 공간
    SOCIO_ECOLOGICAL = "socio-ecological"  # 사람 외의 생명체(나무, 벌 등)와도 공존할 수 있는 공간
    LIMINAL = "liminal"  # 구역 사이에 위치하며 경계가 모호한 전이 공간


class Coordinate(BaseModel):
    lat: float = Field(..., description="위도")
    lng: float = Field(..., description="경도")


SPACE_CREATE_FIELD_TABLE_DESCRIPTION = """
260424 SPACE-P-01 기준 공간 등록 필드 정의:

| 구간 | 한글 필드명 | 필수값 여부 | FE 필드 | BE 저장 필드 | 검색 서비스 전송 값 | 추가 구현 여부 |
| --- | --- | --- | --- | --- | --- | --- |
| SPACE-P-01 | 공간 상태 | 선택, 기본 draft | status | spaces.status | 전송하지 않음 | 구현 완료 |
| SPACE-P-01 | 장소 이름 | completed 저장 시 필수 | name | spaces.name | name | 구현 완료 |
| SPACE-P-01 | 소유 구분 | completed 저장 시 필수 | owner_type | spaces.owner_type | ownership_type | 구현 완료 |
| SPACE-P-01 | 공간 유형 | completed 저장 시 필수 | space_type | spaces.space_type | space_type | 구현 완료 |
| SPACE-P-01 | 공간 유형 설명 | completed 저장 시 필수 | space_type_description | spaces.space_type_description | space_type_description | 구현 완료 |
| SPACE-P-01 | 기본 주소 | completed 저장 시 필수 | address | spaces.address | address | 구현 완료 |
| SPACE-P-01 | 우편번호 | 선택 | zip_code | spaces.zip_code | zip_code | 구현 완료 |
| SPACE-P-01 | 상세 주소 | completed 저장 시 필수 | address_detail | spaces.address_detail | address_detail | 구현 완료 |
| SPACE-P-01 | 좌표 | 권장, 없으면 주소로 보정 시도 | coordinate.lat/lng 또는 latitude/longitude | spaces.coordinate | latitude/longitude | 구현 완료 |
| SPACE-P-01 | 공간 사진 | completed 저장 시 필수 | image_files[] | space_images | image_urls | 구현 완료 |
| SPACE-P-01 | 공간 스토리 | 선택 | memory_narrative | spaces.memory_narrative | memory_narrative | 구현 완료 |

한글 원문 값 전송 기준:

| 한글 필드명 | FE 필드 | 요청 예시 | 저장/전송 기준 |
| --- | --- | --- | --- |
| 장소 이름 | name | "배다리 공유주방" | 사용자 입력 한글 원문 그대로 저장하고 검색 서비스 name으로 전송 |
| 소유 구분 | owner_type | "공공", "민간", "개인" | APK/피그마 선택 라벨 한글값 그대로 저장하고 검색 서비스 owner_type으로 전송 |
| 공간 유형 | space_type | "실내", "야외", "옥상·발코니" | APK/피그마 선택 라벨 한글값 그대로 저장하고 검색 서비스 space_type으로 전송 |
| 공간 유형 설명 | space_type_description | "지역 커뮤니티 활동을 위한 다목적 실내 공간" | 사용자 입력 한글 원문 그대로 저장하고 검색 서비스 space_type_description으로 전송 |
| 기본 주소 | address | "인천 동구 배다리로 10" | 카카오/주소 입력 한글 주소 그대로 저장하고 검색 서비스 address로 전송 |
| 상세 주소 | address_detail | "3층", "커뮤니티룸 A" | 사용자 입력 한글 원문 그대로 저장하고 검색 서비스 address_detail로 전송 |
| 공간 스토리 | memory_narrative | "주민이 함께 운영하는 공유 공간입니다." | 사용자 입력 한글 원문 그대로 저장하고 검색 서비스 memory_narrative로 전송 |

주의:
- 요청 JSON key는 FE 필드명(영문)을 사용한다. 위 한글 필드명은 화면 라벨과 값의 의미를 설명하기 위한 것이며, JSON key를 한글로 보내는 계약은 아니다.
- 소유 구분의 정식 요청 key는 owner_type이다. ownership_type은 검색 서비스 전송 필드명이며, 기존 APK 호환을 위해 입력 alias로만 허용한다.
- 중복 공간 판단 기준은 기본 주소(address) + 상세 주소(address_detail) 조합이다. 같은 기본 주소라도 상세 주소가 다르면 별도 공간으로 등록할 수 있다.
- 이미 completed 상태인 공간 정보 수정은 status를 생략하거나 draft 기본값으로 보내도 completed 상태를 유지하고 검색 서비스 update를 수행한다.
- 운영 시간, 브레이크타임, 인원, 소음, 장비, 정리, 음식, 요금, 아웃컴은 공간 등록이 아니라 /api/spaces/{id}/rules에서 저장한다.
- amenities, accessibility, area_size, fire_ventilation_level, building_condition, safety_equipment_level 등은 260424 SPACE-P-01 입력 필드가 아니므로 신규 공간 등록 request에서는 사용하지 않는다.
""".strip()


SPACE_RULE_FIELD_TABLE_DESCRIPTION = """
260424 SPACE-R-01~08 기준 규칙 등록 필드 정의:

| 구간 | 한글 필드명 | 필수값 여부 | FE 필드 | BE 저장 필드 | 검색 서비스 전송 값 | 추가 구현 여부 |
| --- | --- | --- | --- | --- | --- | --- |
| SPACE-R-01 | 규칙 상태 | 선택, 기본 draft | status | space_rule_sets.status | 전송하지 않음 | 구현 완료 |
| SPACE-R-01 | 등록 단계 | 선택 | registration_stage | space_rule_sets.registration_stage | 전송하지 않음 | 구현 완료 |
| SPACE-R-01 | 운영 기간 | 선택. 특정 기간이면 시작/종료일 권장 | admin_rules.operation_period, admin_rules.operation_period_type, admin_rules.operation_start_date, admin_rules.operation_end_date | spaces.operation_period_type/start_date/end_date, admin_rules 동일 키 | operation_period 및 admin_rules 기간 키 | 구현 완료 |
| SPACE-R-01 | 운영 시간 | 선택. 단일 시간 문자열 또는 요일별 시간 객체 | admin_rules.operation_hours | admin_rules.operation_hours, spaces.weekly_operating_schedule, spaces.opening_hours | opening_hours 및 admin_rules.operation_hours | 구현 완료 |
| SPACE-R-01 | 브레이크타임 | 선택 | admin_rules.break_times | admin_rules.break_times | admin_rules.break_times | 구현 완료 |
| SPACE-R-01 | 출입 방식 | 선택 | admin_rules.entry_method | admin_rules.entry_method | admin_rules.entry_method | 구현 완료 |
| SPACE-R-01 | 별도 출입 공지 | 선택. entry_method가 별도 출입 공지일 때 입력 권장 | admin_rules.entry_notice 또는 entry_notice | spaces.entry_notice, admin_rules.entry_notice | entry_notice 및 admin_rules.entry_notice | 신규 추가 |
| SPACE-R-01 | 승인 방식 | 선택 | admin_rules.approval_method | admin_rules.approval_method | admin_rules.approval_method | 구현 완료 |
| SPACE-R-02 | 최소 수용 인원 | 선택 | admin_rules.min_capacity | admin_rules.min_capacity | min_capacity | 구현 완료 |
| SPACE-R-02 | 최대 수용 인원 | 선택 | admin_rules.max_capacity | admin_rules.max_capacity | max_capacity | 구현 완료 |
| SPACE-R-03 | 허용 데시벨 | 선택 | admin_rules.allowed_decibel | admin_rules.allowed_decibel | admin_rules.allowed_decibel | 구현 완료 |
| SPACE-R-03 | 조용한 시간 | 선택 | admin_rules.quiet_hours | admin_rules.quiet_hours | admin_rules.quiet_hours | 구현 완료 |
| SPACE-R-04 | 사용 제한 기기 | 선택, 사용자 추가 가능 | admin_rules.restricted_equipment[] | admin_rules.restricted_equipment | admin_rules.restricted_equipment, 한글 원문 배열 | 구현 완료 |
| SPACE-R-04 | 사용 후 정리 항목 | 선택, 사용자 추가 가능 | admin_rules.cleanup_items[] | admin_rules.cleanup_items | admin_rules.cleanup_items, 한글 원문 배열 | 구현 완료 |
| SPACE-R-05 | 식음료 설정 - 음식 정책 | 선택 | admin_rules.food_policy, admin_rules.food_policy_code | admin_rules.food_policy, admin_rules.food_policy_code | food_policy, food_policy_code, admin_rules.food_policy/code | canonical code 신규 추가 |
| SPACE-R-05 | 식음료 설정 - 음주 정책 | 선택 | admin_rules.alcohol_policy, admin_rules.alcohol_policy_code | admin_rules.alcohol_policy, admin_rules.alcohol_policy_code | alcohol_policy, alcohol_policy_code, admin_rules.alcohol_policy/code | canonical code 신규 추가 |
| SPACE-R-06 | 제공 장비 설정 | 선택, 사용자 추가 가능 | admin_rules.provided_equipment[] | admin_rules.provided_equipment | admin_rules.provided_equipment, 한글 원문 배열 | 구현 완료 |
| SPACE-R-07 | 요금 정책 | 선택 | admin_rules.pricing | admin_rules.pricing | fee_type, usage_fee, admin_rules.pricing | 구현 완료 |
| SPACE-R-08 | 아웃컴 설명 | 선택 | outcome_description | space_rule_sets.outcome_description | outcome_description | 구현 완료 |
| SPACE-R-08 | 아웃컴 키워드 | 선택 | outcome_keywords[] | admin_rules.outcome_keywords, admin_rules.activity_tags | activity_tags 및 admin_rules.activity_tags | 구현 완료 |
| 최종 | 최종 활성화 | 선택, 완료 시 true | is_active | space_rule_sets.is_active, spaces.status | 활성화/활성 규칙 수정 시 검색 서비스 공간 sync 실행 | 구현 완료 |

주의:
- 특정 기간은 `operation_period_type="SPECIFIC"`, `operation_start_date="YYYY-MM-DD"`, `operation_end_date="YYYY-MM-DD"`를 함께 전송한다. 서버는 저장 시 `operation_period`를 `YYYY-MM-DD ~ YYYY-MM-DD`로 정규화하고, 공간 상세 조회에서 `operation_period_label`로 내려준다.
- 요일별 운영은 `operation_hours`에 `{ "월": "10:00-19:00", "수": "10:00-19:00", "금": "10:00-19:00" }`처럼 전송한다. 포함하지 않은 요일은 휴무로 저장되며, 이 값이 예약 가능 여부 검증에 사용된다. 기존 단일 문자열 `"10:00-19:00"`은 매일 운영으로 해석한다.
- 이벤트 날짜가 공간의 특정 운영 기간을 벗어나면 자동허가가 아니라 최소 `LIGHT_DELIBERATION`으로 판정한다.
- 출입 방식이 별도 출입 공지인 경우 `entry_notice`에 사용자에게 보여줄 공지 문구를 한글 원문으로 보낸다.
- SPACE-R-05는 Figma 260522 기준 식음료 설정 화면이며 food_policy와 alcohol_policy를 한 화면에서 함께 저장한다.
- food_policy_code 신규 선택지: NO_FOOD_DRINK(반입 금지), MEALS_ALLOWED(간단한 다과·식사 허용, 현장 조리 제외). 구버전 LIGHT_SNACKS_ALLOWED 입력은 MEALS_ALLOWED로 전환한다. 과거 신청 규칙 사본은 변경하지 않는다.
- alcohol_policy_code 권장값: NO_ALCOHOL(모든 음주 불가), LIMITED_ALCOHOL(제한적 음주 허용), ALCOHOL_ALLOWED(모든 음주 허용).
- 기존 FE 호환을 위해 food_policy/alcohol_policy 한글 라벨 문자열은 계속 허용하며, 정책 판정은 신규 code를 우선 사용한다.
- 사용 제한 기기, 사용 후 정리 항목, 제공 장비 설정은 사용자가 직접 항목을 추가할 수 있으므로 영어 enum으로 변환하지 않고 한글 원문 배열로 저장/전송한다.
- 이미 completed/active 상태인 규칙 수정은 is_active를 생략해도 active/completed 상태를 유지하고 검색 서비스 update를 수행한다.
- governance_method, governance_details, amenities, accessibility, activity_purpose, additional_filter, fire_ventilation_level 등은 260424 SPACE-R-01~08 입력 필드가 아니므로 신규 규칙 request에서는 사용하지 않는다.

구버전 키 대체 기준:

| 구버전 키 | 신규 표준 키 | 상태 | 설명 |
| --- | --- | --- | --- |
| admin_rules.capacity | admin_rules.max_capacity | deprecated | 최대 수용 인원은 max_capacity로 보낸다. |
| admin_rules.time | admin_rules.operation_hours | deprecated | 운영 시간은 operation_hours로 보낸다. |
| admin_rules.noise | admin_rules.allowed_decibel | deprecated | 허용 데시벨은 allowed_decibel로 보낸다. |
| admin_rules.cleanup_equipment | admin_rules.cleanup_items | deprecated | 사용 후 정리 항목은 cleanup_items 한글 배열로 보낸다. |
| admin_rules.food_beverage_cost | admin_rules.food_policy | deprecated | 음식 정책은 food_policy로 보낸다. |
| admin_rules.activity_purpose | 사용하지 않음 | deprecated | 260424 SPACE-R-01~08 신규 입력 필드가 아니다. |
""".strip()


# 저장 의도: FE에서 불러온 status 그대로 보내면 됨
SpaceStatus = Literal["draft", "completed"]
SpaceRegistrationStage = Literal[
    "basic_info",
    "space_type",
    "operation",
    "capacity",
    "safety",
    "noise",
    "management",
    "pricing",
    "outcome",
    "rules",
]


def _normalize_legacy_space_status(value: Any) -> Any:
    # 이전 데이터나 외부 동기화 데이터의 active는 FE 계약상 completed로 내려준다.
    if isinstance(value, str) and value.strip().lower() == "active":
        return "completed"
    return value


class SpaceCreateRequest(BaseModel):
    """공간 등록 요청. FE 화면 순서대로 부분 저장하며 status로 임시저장/입력완료 의도를 구분한다."""

    model_config = ConfigDict(
        json_schema_extra={
            "x-modified-at": "2026-02-19",
            "x-changelog": "공간 상태는 draft/completed로 통일. 공간은 status만 사용하고, 진행상태는 규칙에서만 관리. completed 저장 시 address_detail 필수.",
            "description": SPACE_CREATE_FIELD_TABLE_DESCRIPTION,
            "examples": [
                {
                    "status": "draft",
                    "name": "배다리 공유주방",
                    "owner_type": "공공",
                    "space_type": "실내",
                    "space_type_description": "지역 커뮤니티 활동을 위한 다목적 실내 공간",
                    "address": "인천 동구 배다리로 10",
                    "zip_code": "22512",
                    "address_detail": "3층",
                    "coordinate": {"lat": 37.4769, "lng": 126.6368},
                    "memory_narrative": "주민이 함께 운영하는 공유 공간입니다.",
                    "entry_notice": "출입 비밀번호는 예약 확정 후 알림으로 안내됩니다.",
                }
            ],
        }
    )

    status: SpaceStatus = Field(
        "draft",
        description=(
            "공간 상태. enum: draft, completed. "
            "draft는 임시저장 및 규칙 미완료 상태를 의미한다. "
            "공간 등록 API에서 completed로 보내면 필수값 검증과 공간 정보 저장은 완료되지만, "
            "실제 공간 DB status는 규칙 최종 활성화 전까지 draft로 유지된다. "
            "이미 completed인 공간 수정에서는 status를 생략해도 completed 상태를 유지한다."
        ),
    )

    # --- 화면 1~2: 기본 정보 / 공간 유형 ---
    name: Optional[str] = Field(None, description="장소 이름 (최종 저장 시 필수)")
    owner_type: Optional[str] = Field(None, description="공간 소유 구분 (최종 저장 시 필수). 정식 요청 key는 owner_type이며, ownership_type은 기존 APK 호환 alias로만 허용.")
    space_type: Optional[str] = Field(None, description="공간 유형 (최종 저장 시 필수)")
    space_type_description: Optional[str] = Field(None, description="공간 유형 설명 (커뮤니티 정원, 공유 작업실 등)")
    address: Optional[str] = Field(None, description="기본 주소 (최종 저장 시 필수)")
    zip_code: Optional[str] = Field(None, description="우편번호")
    address_detail: Optional[str] = Field(None, description="상세 주소 (동, 호, 층 등, 최종 저장 시 필수)")
    coordinate: Optional[Dict[str, Any]] = Field(
        None,
        description="좌표. {'lat': float, 'lng': float} 또는 {'latitude': float, 'longitude': float}를 허용하며 BE가 lat/lng로 정규화한다.",
    )
    memory_narrative: Optional[str] = Field(None, description="공간에 대한 스토리 (선택)")
    entry_notice: Optional[str] = Field(None, description="별도 출입 공지 내용. 출입 방식이 별도 출입 공지일 때 사용자에게 보여줄 한글 안내 문구")
    # 공간 사진은 /api/spaces multipart 요청의 image_files 로 함께 업로드

    @model_validator(mode="before")
    @classmethod
    def normalize_null_string_literals(cls, data: Any) -> Any:
        normalized = normalize_coordinate_payload(normalize_null_literals(data))
        if isinstance(normalized, dict):
            payload = dict(normalized)
            owner_type = payload.get("owner_type")
            ownership_type = payload.get("ownership_type")
            if (owner_type is None or (isinstance(owner_type, str) and not owner_type.strip())) and ownership_type is not None:
                payload["owner_type"] = ownership_type
            return payload
        return normalized


class SpaceCreateResponse(BaseModel):
    success: bool
    message: Dict[str, Any] = Field(
        ...,
        description="code(응답코드), content(메시지) 포함. 예: {\"code\": \"REGISTER_SUCCESS_NEXT\", \"content\": \"이제 공간을...\", \"assets\": [], \"components\": {}}",
    )
    id: Optional[int] = None


class SpaceListResponse(BaseModel):
    """공간 검색/목록 응답. 무한스크롤용 기본 5개, 정렬: 내 임시저장 우선 → 완료 공간, 등록일 최신순."""
    items: List[Any] = Field(default_factory=list, description="공간 목록")
    total_count: int = Field(0, description="전체 개수")
    limit: int = Field(5, description="요청 limit (기본 5, 무한스크롤)")
    offset: int = Field(0, description="요청 offset")
    message: Optional[Dict[str, str]] = Field(
        None,
        description="total_count=0일 때만 포함. code(NO_SEARCH_RESULTS), content(검색 결과가 없습니다)",
    )


class SpaceOwnerSummary(BaseModel):
    user_id: Optional[int] = Field(None, description="공간등록자 user id")
    nickname: Optional[str] = Field(None, description="공간등록자 닉네임")
    profile_image: Optional[str] = Field(None, description="공간등록자 프로필 이미지 키")
    score: Optional[float] = Field(None, description="공간등록자 신뢰 점수")
    level: Optional[int] = Field(None, description="공간등록자 레벨")
    introduce: Optional[str] = Field(None, description="공간등록자 소개")


class SpacePeerGroupSummary(BaseModel):
    peer_group_id: int = Field(..., description="피어그룹 ID")
    group_name: str = Field(..., description="피어그룹 이름")
    description: Optional[str] = Field(None, description="피어그룹 설명")
    tags: List[str] = Field(default_factory=list, description="피어그룹 태그")
    address: Optional[str] = Field(None, description="피어그룹 주소")
    member_count: int = Field(0, description="피어그룹 멤버 수")


class SpaceResponse(BaseModel):
    id: int
    space_id: str
    status: SpaceStatus = Field(..., description="공간 상태. enum: draft, completed")
    name: str
    space_type: str
    space_type_description: Optional[str] = None
    owner_type: Optional[str] = None
    address: str
    zip_code: Optional[str] = None
    address_detail: Optional[str] = None
    coordinate: Optional[Dict[str, Any]] = None
    sensors: Dict[str, Any] = {}
    opening_hours: Optional[Dict[str, Any]] = Field(None, description="운영 시간 원본 JSON")
    opening_hours_summary: Optional[str] = Field(None, description="운영 시간 표시 문자열. 예: 매일 09:00-18:00")
    operation_period_type: Optional[str] = Field(None, description="운영 기간 유형. ALWAYS | SPECIFIC")
    operation_start_date: Optional[date] = Field(None, description="특정 운영 기간 시작일")
    operation_end_date: Optional[date] = Field(None, description="특정 운영 기간 종료일")
    timezone: str = Field("Asia/Seoul", description="예약 및 운영 일정 기준 IANA 시간대")
    weekly_operating_schedule: Optional[Dict[str, Any]] = Field(
        None,
        description="신규 예약용 주간 운영 일정. null이면 기존 opening_hours를 조회용으로 유지합니다.",
    )
    operation_period_label: Optional[str] = Field(None, description="FE 표시용 운영 기간. 예: 상시, 2026-06-09 ~ 2026-06-13")
    operation_period_display: Optional[str] = Field(None, description="operation_period_label alias")
    entry_method: Optional[str] = Field(None, description="출입 방식. FREE_ENTRY | SEPARATE_NOTICE 또는 한글 라벨")
    entry_notice: Optional[str] = Field(None, description="별도 출입 공지 내용")
    entry_notice_start_date: Optional[date] = Field(None, description="별도 출입 공지 시작일(legacy)")
    entry_notice_end_date: Optional[date] = Field(None, description="별도 출입 공지 종료일(legacy)")
    access_frequency: Optional[str] = None
    is_verified: bool = Field(False, description="공간 진위 검증 완료 여부")
    verification_status: Optional[str] = Field(None, description="공간 검증 상태. UNVERIFIED | REQUESTED | IN_REVIEW | APPROVED | REJECTED | EXPIRED. NEEDS_REVERIFICATION은 과거 호환 값이며 정보·규칙 수정으로 검증을 해제하지 않습니다.")
    verified_at: Optional[datetime] = Field(None, description="공간 검증 승인 시각")
    last_verification_request_id: Optional[int] = Field(None, description="최근 공간 검증 요청 ID")
    verification_request_available: bool = Field(False, description="상태 기준 검증 요청 가능 여부. 최초 등록 이후에도 사용합니다. 실제 요청은 공간 소유자만 가능하므로 FE는 소유자 관리 화면에 표시합니다. 승인 완료·요청 대기 중에는 false, 보완·반려·만료·미검증은 true입니다.")
    verification_request_endpoint: Optional[str] = Field(None, description="검증 요청 가능 시 POST할 API 경로. 기존 공간도 동일 경로를 사용합니다.")
    rating: float
    memory_narrative: Optional[str] = None
    floor_info: Optional[str] = None
    space_infos: Optional[Dict[str, Any]] = None
    fee_type: Optional[str] = Field(None, description="현재 활성 규칙 기준 요금 유형. 무료 | 유료 | 기부")
    fee_policy: Optional[str] = Field(None, description="fee_type과 동일한 요금 정책")
    fee_amount: Optional[int] = Field(None, description="현재 요금 단위당 기본 금액. 무료이면 0")
    fee_duration: Optional[int] = Field(None, description="요금 단위 수량")
    fee_time_unit: Optional[str] = Field(None, description="요금 시간 단위. hours | mins | days")
    fee_amount_unit: Optional[str] = Field(None, description="통화 코드. 예: KRW")
    is_free: Optional[bool] = Field(None, description="현재 요금 정책의 무료 여부. null이면 미확인")

    assets: Optional[List[Dict[str, Any]]] = []
    # 관계형 데이터 (computed properties)
    #    characteristics: List[str] = []
    characteristics_detailed: List[Dict[str, Any]] = Field(default=[], serialization_alias="characteristics")
    #    temporal_patterns: List[str] = []
    temporal_patterns_detailed: List[Dict[str, Any]] = Field(default=[], serialization_alias="temporal_patterns")
    #    outcome_affordances: List[str] = []
    outcome_affordances_detailed: List[Dict[str, Any]] = Field(default=[], serialization_alias="outcome_affordances")
    #    governance_modes: List[str] = []
    governance_modes_detailed: List[Dict[str, Any]] = Field(default=[], serialization_alias="governance_modes")
    #    norms: List[str] = []
    norms_detailed: List[Dict[str, Any]] = Field(default=[], serialization_alias="norms")
    owner_profile: Optional[SpaceOwnerSummary] = Field(None, description="공간등록자 요약 정보")
    peer_groups: List[SpacePeerGroupSummary] = Field(default_factory=list, description="이 공간과 연결된 활성 피어그룹 목록")
    distance_km: Optional[float] = Field(None, description="latitude/longitude 전달 시 현재 위치 기준 거리(km)")
    created_at: Optional[datetime] = Field(None, description="공간 등록 시각")
    deep_link: Optional[str] = Field(None, description="앱 커스텀 스킴 링크. 예: wesharing://space/{space_id}")
    universal_link: Optional[str] = Field(None, description="Universal/App Link 웹 링크. 예: https://wesharing.co.kr/space/{space_id}")
    open_link: Optional[str] = Field(None, description="브라우저/카카오톡 fallback용 앱 열기 링크. 예: https://wesharing.co.kr/open/space/{space_id}")

    @model_validator(mode="after")
    def set_verification_request_action(self):
        self.verification_request_available = not self.is_verified and self.verification_status in {None, "UNVERIFIED", "IN_REVIEW", "REJECTED", "EXPIRED", "NEEDS_REVERIFICATION", "CANCELLED"}
        self.verification_request_endpoint = f"/api/spaces/{self.id}/verification-requests" if self.verification_request_available else None
        return self

    @field_validator("status", mode="before")
    @classmethod
    def normalize_status(cls, value: Any) -> Any:
        return _normalize_legacy_space_status(value)

    class Config:
        from_attributes = True
        populate_by_name = True  # alias와 실제 이름 모두 허용


class Space(BaseModel):
    id: int
    name: str
    type: str
    address: str
    coordinate: Optional[Coordinate]
    owner_id: str
    request_type: str
    capacity: int
    area_size: float
    amenities: List[str]
    accessibility: List[str]
    sensors: Dict[str, bool]  # {'noise': True, 'cctv': False}
    opening_hours: str
    max_mins_per_use: int
    min_hours_per_use: int
    access_frequency: str
    fee_type: str
    status: SpaceStatus = Field(..., description="공간 상태. enum: draft, completed")
    updated_at: str
    characteristics: List[str]  # 나무 그늘 쉼터, 꿀벌 정원, 공동 텃밭
    temporal_pattern: str
    outcome_affordance: List[str]  # 녹지 쉼터, 도시 농업, 나눔 서가, 공유 냉장고
    governance_mode: Optional[GovernanceMode] = Field(None, description="운영 방식")
    rating: float

    @field_validator("status", mode="before")
    @classmethod
    def normalize_status(cls, value: Any) -> Any:
        return _normalize_legacy_space_status(value)


# --- 공간 규칙 세트 ---
RuleStatus = Literal["draft", "completed"]


class RuleRegistrationStage(BaseEnum):
    SPACE_CATEGORY = "space_category"  # 공간 유형/카테고리
    OPERATION_POLICY = "operation_policy"  # 기본 운영 방식
    CAPACITY_SETTING = "capacity_setting"  # 수용 인원
    GROUP_SETTING = "group_setting"  # 이용 집단/대상
    TIME_SETTING = "time_setting"  # 소음 및 필수 시간
    FOOD_BEVERAGE_SETTING = "food_beverage_setting"  # 식음료 설정(SPACE-R-05)
    MANAGEMENT_SETTING = "management_setting"  # 관리 및 정비
    PRICING_SETTING = "pricing_setting"  # 비용/보증금
    OUTCOME_SETTING = "outcome_setting"  # 아웃컴/운영 의도
    FINAL_REVIEW = "final_review"  # 최종 확인


class SpaceRuleBreakTime(BaseModel):
    """SPACE-R-01 브레이크타임 항목."""

    start: Optional[str] = Field(None, description="브레이크타임 시작 시간. 예: 12:00")
    end: Optional[str] = Field(None, description="브레이크타임 종료 시간. 예: 13:00")
    label: Optional[str] = Field(None, description="브레이크타임 라벨. 예: 점심 정비")

    @model_validator(mode="before")
    @classmethod
    def normalize_null_string_literals(cls, data: Any) -> Any:
        return normalize_null_literals(data)


class SpaceRulePricing(BaseModel):
    """SPACE-R-07 요금 정책."""

    model_config = ConfigDict(extra="allow")

    is_free: Optional[bool] = Field(None, description="무료 여부")
    fee_type: Optional[str] = Field(None, description="요금 유형. 예: 무료, 유료, 기부")
    usage_fee: Optional[int] = Field(None, description="검색 서비스 usage_fee로 전송되는 기본 이용 금액")
    base_fee_per_hour: Optional[int] = Field(None, description="시간당 기본 요금")
    extra_person_base_count: Optional[int] = Field(None, description="추가 인원 요금이 적용되기 전 기준 인원")
    extra_person_fee: Optional[int] = Field(None, description="기준 인원 초과 시 1인당 추가 요금")
    discount_policy: Optional[List[str]] = Field(None, description="할인 정책 목록. 예: 장기 예약 할인")

    @model_validator(mode="before")
    @classmethod
    def normalize_null_string_literals(cls, data: Any) -> Any:
        return normalize_null_literals(data)


class SpaceAdminRules(BaseModel):
    """260424 SPACE-R-01~08 기준 규칙 입력 스키마."""

    model_config = ConfigDict(
        extra="allow",
        json_schema_extra={
            "description": (
                "260424 SPACE-R-01~08 기준 admin_rules 표준 스키마. "
                "문서에 없는 추가 키는 호환을 위해 수신할 수 있지만, FE 신규 구현은 아래 표준 키를 사용한다. "
                "restricted_equipment, cleanup_items, provided_equipment는 사용자가 항목을 직접 추가할 수 있으므로 한글 원문 배열로 보낸다."
            ),
            "examples": [
                {
                    "operation_period": "2026-06-09 ~ 2026-06-13",
                    "operation_period_type": "SPECIFIC",
                    "operation_start_date": "2026-06-09",
                    "operation_end_date": "2026-06-13",
                    "operation_hours": "10:00-22:00",
                    "break_times": [{"start": "12:00", "end": "13:00", "label": "점심 정비"}],
                    "entry_method": "자유출입",
                    "entry_notice": "출입 비밀번호는 예약 확정 후 알림으로 안내됩니다.",
                    "approval_method": "숙의 필수",
                    "min_capacity": 2,
                    "max_capacity": 8,
                    "allowed_decibel": 70,
                    "quiet_hours": "21:00-09:00",
                    "restricted_equipment": ["스피커", "화기"],
                    "cleanup_items": ["쓰레기 분리수거 및 배출", "가구 및 비품 원위치"],
                    "food_policy": "간단한 다과·식사 허용",
                    "food_policy_code": "MEALS_ALLOWED",
                    "alcohol_policy": "음주 금지",
                    "alcohol_policy_code": "NO_ALCOHOL",
                    "provided_equipment": ["빔 프로젝터", "무선 마이크"],
                    "pricing": {
                        "is_free": False,
                        "fee_type": "유료",
                        "usage_fee": 15000,
                        "base_fee_per_hour": 15000,
                        "extra_person_base_count": 4,
                        "extra_person_fee": 5000,
                        "discount_policy": ["장기 예약 할인", "커뮤니티 기여 멤버 할인"],
                    },
                    "outcome_keywords": ["커뮤니티", "문화, 창작"],
                }
            ],
        },
    )

    operation_period: Optional[str] = Field(None, description="SPACE-R-01 운영 기간 표시값. 예: 상시, 2026-05-01~2026-12-31")
    operation_period_type: Optional[Literal["ALWAYS", "SPECIFIC"]] = Field(None, description="SPACE-R-01 운영 기간 유형. ALWAYS=상시, SPECIFIC=특정 기간")
    operation_start_date: Optional[date] = Field(None, description="SPACE-R-01 특정 기간 시작일. operation_period_type=SPECIFIC일 때 권장/필수")
    operation_end_date: Optional[date] = Field(None, description="SPACE-R-01 특정 기간 종료일. operation_period_type=SPECIFIC일 때 권장/필수")
    operation_hours: Optional[str | Dict[str, str]] = Field(
        None,
        description=(
            "SPACE-R-01 운영 시간. 단일 시간 문자열(예: 10:00-22:00) 또는 요일별 시간 객체를 허용한다. "
            "요일별 객체 예: {\"월\": \"10:00-19:00\", \"수\": \"10:00-19:00\", \"금\": \"10:00-19:00\"}. "
            "요일별 객체가 오면 예약 검증용 주간 일정으로도 저장된다."
        ),
    )
    break_times: Optional[List[SpaceRuleBreakTime]] = Field(None, description="SPACE-R-01 브레이크타임 목록")
    entry_method: Optional[str] = Field(None, description="SPACE-R-01 출입 방식. 예: 자유출입, 비밀번호, 관리자 확인")
    entry_notice: Optional[str] = Field(None, description="SPACE-R-01 별도 출입 공지 내용. entry_method가 별도 출입 공지일 때 사용자에게 보여줄 한글 안내 문구")
    approval_method: Optional[str] = Field(None, description="SPACE-R-01 승인 방식. 예: 자동 승인, 관리자 승인, 숙의 필수")
    min_capacity: Optional[int] = Field(None, description="SPACE-R-02 최소 수용 인원. 검색 서비스 min_capacity로 전송")
    max_capacity: Optional[int] = Field(None, description="SPACE-R-02 최대 수용 인원. 검색 서비스 max_capacity로 전송")
    allowed_decibel: Optional[int] = Field(None, description="SPACE-R-03 허용 데시벨. 검색 서비스 allowed_decibel로 전송")
    quiet_hours: Optional[str] = Field(None, description="SPACE-R-03 조용한 시간. 예: 21:00-09:00")
    restricted_equipment: Optional[List[str]] = Field(
        None,
        description="SPACE-R-04 사용 제한 기기. 사용자 추가 가능 필드이므로 한글 원문 배열로 전송. 예: [\"스피커\", \"화기\"]",
    )
    cleanup_items: Optional[List[str]] = Field(
        None,
        description="SPACE-R-04 사용 후 정리 항목. 사용자 추가 가능 필드이므로 한글 원문 배열로 전송.",
    )
    food_policy: Optional[str] = Field(None, description="SPACE-R-05 음식 반입: 반입 금지 / 간단한 다과·식사 허용. 현장 조리는 모임 신청별 추가 검토")
    food_policy_code: Optional[Literal["NO_FOOD_DRINK", "MEALS_ALLOWED"]] = Field(
        None,
        description="공간 음식 신규 선택지: NO_FOOD_DRINK | MEALS_ALLOWED. MEALS_ALLOWED는 현장 조리 허용이 아님. 구버전 LIGHT_SNACKS_ALLOWED 요청은 MEALS_ALLOWED로 변환하며 과거 신청 사본은 유지한다.",
    )
    alcohol_policy: Optional[str] = Field(
        None,
        description="SPACE-R-05 식음료 설정 - 음주 정책 라벨. 예: 반입 금지, 음주 금지, 제한적 음주 허용, 음주 허용. 검색 서비스 admin_rules.alcohol_policy로 전송하며 이벤트 alcohol_policy와 정책/리스크 비교에 사용한다.",
    )
    alcohol_policy_code: Optional[Literal["NO_ALCOHOL", "LIMITED_ALCOHOL", "ALCOHOL_ALLOWED"]] = Field(
        None,
        description="SPACE-R-05 식음료 설정 - 음주 정책 canonical code. NO_ALCOHOL | LIMITED_ALCOHOL | ALCOHOL_ALLOWED. 음식 정책의 '반입 금지'와 구분하기 위해 정책 판정에 우선 사용한다.",
    )
    provided_equipment: Optional[List[str]] = Field(
        None,
        description="SPACE-R-06 제공 장비 설정. 사용자 추가 가능 필드이므로 한글 원문 배열로 전송.",
    )
    pricing: Optional[SpaceRulePricing] = Field(None, description="SPACE-R-07 요금 정책")
    outcome_keywords: Optional[List[str]] = Field(None, description="SPACE-R-08 아웃컴 키워드. 검색 서비스 activity_tags로도 전송됨")
    activity_tags: Optional[List[str]] = Field(None, description="검색 서비스 activity_tags로 활용 가능한 태그 목록. 없으면 outcome_keywords 값을 사용한다.")

    capacity: Optional[Any] = Field(None, deprecated=True, description="Deprecated. 구버전 키. 신규 FE는 max_capacity를 사용한다.")
    time: Optional[Any] = Field(None, deprecated=True, description="Deprecated. 구버전 키. 신규 FE는 operation_hours를 사용한다.")
    noise: Optional[Any] = Field(None, deprecated=True, description="Deprecated. 구버전 키. 신규 FE는 allowed_decibel을 사용한다.")
    cleanup_equipment: Optional[Any] = Field(None, deprecated=True, description="Deprecated. 구버전 키. 신규 FE는 cleanup_items를 사용한다.")
    food_beverage_cost: Optional[Any] = Field(None, deprecated=True, description="Deprecated. 구버전 키. 신규 FE는 food_policy를 사용한다.")
    activity_purpose: Optional[Any] = Field(None, deprecated=True, description="Deprecated. 260424 SPACE-R-01~08 기준 신규 입력 필드가 아니다.")

    @field_validator("food_policy_code", mode="before")
    @classmethod
    def legacy_snacks_code(cls, value):
        return "MEALS_ALLOWED" if value == "LIGHT_SNACKS_ALLOWED" else value

    @model_validator(mode="before")
    @classmethod
    def normalize_null_string_literals(cls, data: Any) -> Any:
        return normalize_null_literals(data)


class SpaceRuleSetCreateRequest(BaseModel):
    """규칙 등록. completed/active 규칙 수정 시 is_active 생략은 기존 active 상태 유지로 처리한다."""

    model_config = ConfigDict(
        json_schema_extra={
            "description": SPACE_RULE_FIELD_TABLE_DESCRIPTION,
            "examples": [
                {
                    "status": "draft",
                    "registration_stage": "time_setting",
                    "outcome_description": "우리 공간은 자율 협업과 상호 돌봄 문화를 지향합니다.",
                    "outcome_keywords": ["커뮤니티", "문화, 창작"],
                    "is_active": False,
                    "admin_rules": {
                        "operation_period": "2026-06-09 ~ 2026-06-13",
                        "operation_period_type": "SPECIFIC",
                        "operation_start_date": "2026-06-09",
                        "operation_end_date": "2026-06-13",
                        "operation_hours": "10:00-22:00",
                        "break_times": [{"start": "12:00", "end": "13:00", "label": "점심 정비"}],
                        "entry_method": "자유출입",
                        "entry_notice": "출입 비밀번호는 예약 확정 후 알림으로 안내됩니다.",
                        "approval_method": "숙의 필수",
                        "min_capacity": 2,
                        "max_capacity": 8,
                        "allowed_decibel": 70,
                        "quiet_hours": "21:00-09:00",
                        "restricted_equipment": ["빔 프로젝터", "무선 마이크"],
                        "cleanup_items": ["쓰레기 분리수거 및 배출", "가구 및 비품 원위치"],
                        "food_policy": "간단한 다과·식사 허용",
                        "food_policy_code": "MEALS_ALLOWED",
                        "alcohol_policy": "음주 금지",
                        "alcohol_policy_code": "NO_ALCOHOL",
                        "provided_equipment": ["빔 프로젝터", "무선 마이크"],
                        "pricing": {
                            "base_fee_per_hour": 15000,
                            "is_free": False,
                            "extra_person_base_count": 4,
                            "extra_person_fee": 5000,
                            "discount_policy": ["장기 예약 할인", "커뮤니티 기여 멤버 할인"],
                        },
                    },
                }
            ]
        }
    )

    status: Optional[RuleStatus] = Field(
        "draft",
        description=(
            "규칙 상태. enum: draft, completed. "
            "초기값은 draft. is_active=true가 오면 규칙과 공간의 status를 둘 다 completed로 맞춘다. "
            "이미 active/completed인 규칙 수정에서 status/is_active를 생략하면 기존 completed 상태를 유지한다."
        ),
    )
    registration_stage: Optional[RuleRegistrationStage] = Field(
        None,
        description=(
            "규칙 등록 진행 상태. FE가 현재 완료한 화면 값을 그대로 전송한다. "
            "enum: space_category, operation_policy, capacity_setting, group_setting, "
            "time_setting, food_beverage_setting, management_setting, pricing_setting, outcome_setting, final_review"
        ),
    )
    outcome_description: Optional[str] = Field(
        None,
        description="규칙 등록의 아웃컴/운영 의도 텍스트. 공간이 만들고 싶은 분위기, 문화, 기대 효과를 저장한다.",
    )
    outcome_keywords: Optional[List[str]] = Field(
        None,
        description="아웃컴 선택 키워드 목록. FE 칩 선택값을 그대로 저장하며 검색 서비스 activity_tags와 admin_rules.activity_tags로 함께 전송한다.",
    )
    admin_rules: Optional[SpaceAdminRules] = Field(
        None,
        description=(
            "260424 SPACE-R-01~08 규칙 화면 값을 저장하는 JSON. "
            "권장 키: operation_period, operation_hours, break_times, entry_method, entry_notice, approval_method, "
            "min_capacity, max_capacity, allowed_decibel, quiet_hours, restricted_equipment(string[]), "
            "cleanup_items(string[]), food_policy, food_policy_code, alcohol_policy, alcohol_policy_code, provided_equipment(string[]), pricing(object). "
            "restricted_equipment, cleanup_items, provided_equipment는 사용자 추가 항목을 포함하므로 한글 원문 배열로 보존한다.\n\n"
            f"{SPACE_RULE_FIELD_TABLE_DESCRIPTION}"
        ),
    )
    is_active: Optional[bool] = Field(
        False,
        description=(
            "규칙 최종 활성화 여부. 기본값 false. "
            "true면 규칙 등록 최종 완료로 간주하고, 공간.status와 규칙.status를 모두 completed로 갱신한다. "
            "이미 활성화된 규칙 수정에서 이 값을 생략하면 기존 active/completed 상태를 유지한다. "
            "운영 중인 completed 공간은 자동저장으로 false를 보내 임시 상태로 전환할 수 없다."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def normalize_null_string_literals(cls, data: Any) -> Any:
        return normalize_null_literals(data)


class SpaceRuleSetResponse(BaseModel):
    """공간 규칙 세트 응답."""

    id: int
    space_id: int
    status: RuleStatus = Field("draft", description="규칙 상태. enum: draft, completed")
    registration_stage: Optional[RuleRegistrationStage] = None
    is_active: bool = False
    outcome_description: Optional[str] = None
    outcome_keywords: Optional[List[str]] = None
    admin_rules: Optional[Dict[str, Any]] = None
    message: Optional[Dict[str, Any]] = Field(
        None,
        description="선택 메시지. 중복 주소 관리자 검토 필요 등 상태 안내용 code/content를 포함할 수 있습니다.",
    )
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class SpaceRuleSetHistoryResponse(BaseModel):
    """공간 규칙 변경 이력 응답."""

    id: int
    space_rule_set_id: int
    before: Optional[Dict[str, Any]] = None
    after: Optional[Dict[str, Any]] = None
    major_version: Optional[int] = Field(None, description="버전 이력의 major 값. 기존 감사 이력은 null")
    minor_version: Optional[int] = Field(None, description="버전 이력의 minor 값. 기존 감사 이력은 null")
    version: Optional[str] = Field(None, description="표시용 누적 버전. 예: v2.1")
    parent_revision_id: Optional[int] = Field(None, description="직전 버전 이력 ID")
    change_type: Optional[str] = Field(None, description="INITIAL | LIGHT_DELIBERATION | SYSTEM_REVIEW | OWNER_EDIT")
    created_by_user_id: Optional[int] = Field(None, description="변경 또는 승인 주체 사용자 ID")
    created_at: Optional[str] = None


class SpaceRuleSetHistoryListResponse(BaseModel):
    """공간 규칙 변경 이력 목록 응답."""

    items: List[SpaceRuleSetHistoryResponse] = Field(default_factory=list)
    total_count: int = 0


SpaceRuleChangeDecision = Literal["APPLY", "KEEP", "REWORK_REQUESTED"]


class SpaceRuleChangeImpactCounts(BaseModel):
    """260522 RCA-01 룰 변경 제안 카드의 누적 신호 집계."""

    trust_signal_count: int = Field(0, description="숙의/이슈/후기에서 룰 변경 근거로 해석된 전체 신호 수")
    consensus_count: int = Field(0, description="긍정/합의/승인 근거 수")
    warning_count: int = Field(0, description="주의/재검토 근거 수")


class SpaceRuleChangeComparisonItem(BaseModel):
    """260522 RCA-03 현재/제안 비교 화면의 변경 항목."""

    field_key: str = Field(..., description="BE/FE가 식별할 필드 키. 예: operation_hours, max_capacity, food_policy")
    label: str = Field(..., description="화면 표시용 한글 라벨. 예: 운영시간, 최대 인원")
    current_value: Optional[Any] = Field(None, description="현재 공간 룰 값")
    proposed_value: Optional[Any] = Field(None, description="제안 룰 값")
    reason: Optional[str] = Field(None, description="변경 근거/숙의 요약")
    source: Optional[str] = Field(None, description="근거 출처. LIGHT_DELIBERATION, GENERAL_DELIBERATION 등")
    applicable: bool = Field(True, description="적용 가능한 표준 룰 필드인지 여부. false면 비교 표시는 가능하지만 자동 반영하지 않음")
    item_id: Optional[str] = None
    direction: Optional[str] = None
    status: Optional[str] = Field(None, description="READY | EVIDENCE_NEEDED | NEEDS_REVIEW | APPLIED | REJECTED")
    evidence: Optional[Dict[str, Any]] = Field(None, description="제공자에게만 공개하는 집계·근거 연결 정보. 원문·사진 사본 없음")
    validation_errors: List[str] = Field(default_factory=list)
    actual_applied_value: Optional[Any] = None


class SpaceRuleRevision(BaseModel):
    """공간 기본 규칙의 누적 버전 정보."""

    revision_id: Optional[int] = None
    major_version: int = 1
    minor_version: int = 0
    version: str = "v1.0"
    change_type: str = "INITIAL"
    parent_revision_id: Optional[int] = None


class SpaceRuleChangeProposalSummary(BaseModel):
    """260522 RCA-01 룰 변경 제안 목록 카드."""

    proposal_id: str = Field(..., description="룰 변경 제안 식별자. DML 숙의 기반은 deliberation-{id}, SLM current 기반은 apind-{encoded_id} 형식")
    apind_proposal_id: Optional[str] = Field(None, description="연결된 SLM 원본 rcp_ ID. DML 독립 제안은 null. 외부 decision의 proposal_id로 사용")
    deliberation_id: Optional[int] = Field(None, description="DML EventDeliberation 기반 제안이면 event_deliberations.id, SLM current 기반이면 null")
    event_id: Optional[int] = Field(None, description="출처 이벤트 ID. SLM current 기반이며 특정 이벤트에 직접 매핑되지 않으면 null")
    event_title: Optional[str] = Field(None, description="출처 이벤트 제목 또는 SLM 제안 제목")
    status: str = Field(..., description="pending | applied | kept | rework_requested | withdrawn")
    source: str = Field(..., description="LIGHT_DELIBERATION | GENERAL_DELIBERATION | APIND_CURRENT")
    title: str = Field(..., description="제안 제목")
    summary: str = Field(..., description="제안 요약")
    impact_counts: SpaceRuleChangeImpactCounts
    current_rule_version: str = Field("현재 v1.0", description="기존 FE 호환용 현재 버전 라벨. 정확한 값은 current_rule_revision.version을 사용")
    proposed_rule_version: str = Field("제안 v1.1", description="기존 FE 호환용 제안 버전 라벨. 정확한 값은 proposed_rule_revision.version을 사용")
    current_rule_revision: SpaceRuleRevision = Field(default_factory=SpaceRuleRevision)
    proposed_rule_revision: SpaceRuleRevision = Field(default_factory=SpaceRuleRevision)
    changed_fields: List[str] = Field(default_factory=list, description="변경 대상 한글 필드명 목록")
    created_at: Optional[datetime] = None
    decided_at: Optional[datetime] = None
    evidence_version: Optional[str] = None
    baseline_revision_id: Optional[int] = None
    policy_version: Optional[str] = None


class SpaceRuleChangeProposalListResponse(BaseModel):
    """260522 RCA-01 룰 변경 제안 목록 응답."""

    space_id: int
    items: List[SpaceRuleChangeProposalSummary] = Field(default_factory=list)
    total_count: int = 0


class SpaceOwnerRuleChangeProposalItem(SpaceRuleChangeProposalSummary):
    """260522 Trust > 룰 변경 제안 인입 목록 카드. 공간 제공자의 여러 공간 제안을 통합 조회할 때 사용."""

    space_id: int = Field(..., description="룰 변경 제안이 들어온 공간 id")
    space_name: str = Field(..., description="룰 변경 제안이 들어온 공간명")
    space_address: Optional[str] = Field(None, description="공간 기본 주소")
    space_address_detail: Optional[str] = Field(None, description="공간 상세 주소")
    detail_endpoint: str = Field(..., description="제안 상세 조회 endpoint")
    decision_endpoint: str = Field(..., description="공간 등록자 결정 제출 endpoint")


class SpaceOwnerRuleChangeProposalListResponse(BaseModel):
    """260522 Trust > 내 공간 전체 룰 변경 제안 목록 응답."""

    owner_user_id: int
    items: List[SpaceOwnerRuleChangeProposalItem] = Field(default_factory=list)
    total_count: int = 0
    pending_count: int = Field(0, description="아직 적용/유지/재검토 결정이 필요한 제안 수")


class SpaceRuleChangeProposalDetailResponse(BaseModel):
    """260522 RCA-02/RCA-03 룰 변경 제안 상세 및 비교 응답."""

    proposal: SpaceRuleChangeProposalSummary
    current_version: Dict[str, Any] = Field(default_factory=dict, description="현재 룰 버전 카드")
    proposed_version: Dict[str, Any] = Field(default_factory=dict, description="제안 룰 버전 카드")
    comparison: List[SpaceRuleChangeComparisonItem] = Field(default_factory=list)
    can_apply: bool = Field(False, description="현재 사용자가 이 제안을 적용/유지/재검토 결정할 수 있는지")
    evidence_version: Optional[str] = None
    baseline_revision_id: Optional[int] = None
    decision_options: List[SpaceRuleChangeDecision] = Field(
        default_factory=lambda: ["APPLY", "KEEP", "REWORK_REQUESTED"],
        description="FE 버튼 매핑용 결정 옵션. APPLY=변경하기, KEEP=유지하기, REWORK_REQUESTED=재검토 요청",
    )




class SpaceRuleChangeDecisionRequest(OperatingDecisionFields):
    """260522 RCA-03 룰 변경 결정 요청."""

    decision: SpaceRuleChangeDecision = Field(..., description="APPLY=규칙 변경 적용, KEEP=기존 규칙 유지, REWORK_REQUESTED=재검토 요청")
    comment: Optional[str] = Field(None, description="공간 등록자 결정 메모")


class SpaceRuleChangeDecisionResponse(BaseModel):
    """260522 RCA-04 룰 변경 결정 결과."""

    proposal: SpaceRuleChangeProposalSummary
    applied_history_id: Optional[int] = Field(None, description="APPLY 시 생성된 space_rule_set_histories.id")
    applied_rule_set_id: Optional[int] = Field(None, description="APPLY 시 변경된 space_rule_sets.id")
    applied_rule_revision: Optional[SpaceRuleRevision] = Field(None, description="APPLY 시 확정된 누적 규칙 버전")
    message: str
    selected_items: List[str] = Field(default_factory=list)
    actual_applied_values: Dict[str, Any] = Field(default_factory=dict)
    apind_proposal_id: Optional[str] = None
    callback_status: Optional[str] = Field(None, description="로컬 적용과 별도인 AI 결과 통보 상태. 실패 시 재시도")


class SpaceRuleChangeLogItem(BaseModel):
    """260522 RCL-01 룰 변경 로그 목록 카드."""

    log_id: int = Field(..., description="space_rule_set_histories.id")
    space_id: int
    space_rule_set_id: int
    title: str
    summary: str
    changed_fields: List[str] = Field(default_factory=list)
    source_event_id: Optional[int] = None
    source_deliberation_id: Optional[int] = None
    decision: Optional[str] = None
    revision: Optional[SpaceRuleRevision] = None
    created_at: Optional[datetime] = None


class SpaceRuleChangeLogListResponse(BaseModel):
    """260522 RCL-01 룰 변경 로그 목록 응답."""

    space_id: int
    items: List[SpaceRuleChangeLogItem] = Field(default_factory=list)
    total_count: int = 0


class SpaceRuleChangeLogDetailResponse(BaseModel):
    """260522 RCL-02 룰 변경 로그 상세 응답."""

    log: SpaceRuleChangeLogItem
    before: Optional[Dict[str, Any]] = None
    after: Optional[Dict[str, Any]] = None
    comparison: List[SpaceRuleChangeComparisonItem] = Field(default_factory=list)


class SpaceFeedbackReviewItem(BaseModel):
    """공간 상세 > 피드백 탭에 표시할 후기 카드 단위 데이터."""

    review_id: int
    event_id: int
    event_title: str
    activity_date: str
    reviewer_user_id: int
    reviewer_name: str
    overall_experience_rating: int
    space_suitability: str
    one_line_comment: Optional[str] = None
    atmosphere_keywords: List[str] = Field(default_factory=list)
    space_rating: Optional[int] = None
    content_rating: Optional[int] = None
    operation_rating: Optional[int] = None
    food_rating: Optional[int] = None
    operation_adjustment_feedback: Optional[str] = None
    final_open_comments: Optional[str] = None
    created_at: datetime


class SpaceFeedbackEventItem(BaseModel):
    """공간 상세 > 피드백 탭의 최근/전체 이벤트 목록 카드 데이터."""

    event_id: int = Field(..., description="이벤트 ID")
    title: str = Field(..., description="이벤트명")
    activity_date: str = Field(..., description="이벤트 시작일 YYYY-MM-DD")
    activity_end_date: Optional[str] = Field(None, description="이벤트 종료일 YYYY-MM-DD")
    start_time: Optional[str] = Field(None, description="이벤트 시작 시간 HH:MM")
    end_time: Optional[str] = Field(None, description="이벤트 종료 시간 HH:MM")
    schedule_label: Optional[str] = Field(None, description="FE 표시용 일정 문자열. 예: 2026.04.27 10:00~12:00")
    status: str = Field(..., description="정책/숙의/결제 상태(event.status)")
    lifecycle_status: str = Field(..., description="이벤트 진행 생명주기 상태(event.lifecycle_status)")
    expected_participants: int = Field(..., description="예상 참여 인원")
    thumbnail_url: Optional[str] = Field(None, description="공간 대표 이미지 URL. 이벤트 카드 썸네일로 사용 가능")


class SpaceFeedbackEventSummary(BaseModel):
    """공간 상세 > 피드백 탭의 이벤트 집계."""

    total_count: int = Field(0, description="해당 공간의 피드백 탭 공개 이벤트 수(PAYMENT_PENDING/PAYMENT_COMPLETED/EVENT_IN_PROGRESS/EVENT_COMPLETED)")
    in_progress_count: int = Field(0, description="현재 진행중(EVENT_IN_PROGRESS) 이벤트 수")
    items: List[SpaceFeedbackEventItem] = Field(default_factory=list, description="최근/전체 이벤트 목록. 기본 최신 4건")
    limit: int = Field(4, description="이벤트 목록 요청 limit")
    offset: int = Field(0, description="이벤트 목록 요청 offset")


class SpaceFeedbackExperienceSummary(BaseModel):
    """공간 상세 > 피드백 탭의 이용자 경험 요약."""

    average_rating: Optional[float] = Field(None, description="이용자 평균 별점(1~5)")
    review_count: int = Field(0, description="전체 후기 건수")
    positive_experience_rate: Optional[float] = Field(
        None,
        description="공간 적합도 good_fit 비율(%). 화면의 재방문/긍정 경험 지표로 활용 가능",
    )
    average_stay_hours: Optional[float] = Field(None, description="후기가 있는 이벤트 기준 평균 체류 시간(시간)")
    top_keywords: List[str] = Field(default_factory=list, description="후기 atmosphere_keywords 상위 키워드")


class SpaceFeedbackReviewListResponse(BaseModel):
    """공간 상세(C15) 피드백 탭 통합 응답."""

    event_summary: SpaceFeedbackEventSummary = Field(
        default_factory=SpaceFeedbackEventSummary,
        description="최근 이벤트/진행중 이벤트/총 이벤트 목록 요약",
    )
    user_experience: SpaceFeedbackExperienceSummary = Field(
        default_factory=SpaceFeedbackExperienceSummary,
        description="이용자 평점/후기 기반 경험 요약",
    )
    items: List[SpaceFeedbackReviewItem] = Field(default_factory=list, description="공간 이용 후기 목록(최신순)")
    total_count: int = Field(0, description="전체 후기 건수")
    limit: int = Field(20, description="요청 limit")
    offset: int = Field(0, description="요청 offset")
    average_overall_rating: Optional[float] = Field(None, description="공간 후기 평균 별점(1~5). 하위호환용, user_experience.average_rating과 동일")


class SpaceProfileSummaryResponse(BaseModel):
    """공간 프로필/마이페이지 카드에서 쓰는 공간 운영 집계 요약."""

    space_id: int = Field(..., description="로컬 공간 ID")
    space_code: str = Field(..., description="외부 연동용 공간 식별자(space.space_id)")
    total_events: int = Field(0, description="공개 상태 이벤트 총 수")
    active_events: int = Field(0, description="현재 진행중(EVENT_IN_PROGRESS) 이벤트 수")
    recent_events: List[SpaceFeedbackEventItem] = Field(default_factory=list, description="최근 이벤트 카드 목록")
    review_score: Optional[float] = Field(None, description="후기 평균 별점(1~5)")
    revisit_intent_rate: Optional[float] = Field(
        None,
        description="재방문/긍정 경험 지표(%). 현재는 후기 space_suitability=good_fit 비율로 산정",
    )
    average_stay_hours: Optional[float] = Field(None, description="후기가 있는 이벤트 기준 평균 체류 시간")
    review_tags: List[str] = Field(default_factory=list, description="후기 atmosphere_keywords 상위 태그")
    review_summary: Optional[str] = Field(None, description="FE 표시용 후기 요약 문장")
    deep_link: Optional[str] = Field(None, description="앱 커스텀 스킴 링크. 예: wesharing://space/{space_id}")
    universal_link: Optional[str] = Field(None, description="Universal/App Link 웹 링크. 예: https://wesharing.co.kr/space/{space_id}")
    open_link: Optional[str] = Field(None, description="브라우저/카카오톡 fallback용 앱 열기 링크. 예: https://wesharing.co.kr/open/space/{space_id}")
