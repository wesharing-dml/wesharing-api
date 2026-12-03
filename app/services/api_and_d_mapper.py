"""
API&D 공간 API 요청/응답 매핑.
우리 필드·스키마를 API&D API에 맞추고, API&D 응답을 우리 형식으로 변환. API&D 식별자는 space_id.
"""
import re
from typing import Any, Dict, List, Optional

from app.config.base_config import config
from app.models.spaces import Space
from app.utils.display_labels import EQUIPMENT_LABELS, display_label_list, normalize_rule_display_values


# 우리 검색값 -> API&D API 필터값 매핑
_PURPOSE_TO_API_AND_D: Dict[str, str] = {
    "미팅": "meeting",
    "요리": "cooking",
    "휴식": "rest",
    "파티": "party",
}
_SPACE_TYPE_TO_API_AND_D: Dict[str, str] = {
    "실내": "indoor",
    "야외": "outdoor",
    "옥상": "rooftop",
    "옥상·발코니": "rooftop",
}

_SPACE_TYPE_VALUE_MAP: Dict[str, str] = {
    "실내": "실내",
    "야외": "야외",
    "실외": "야외",
    "옥상": "옥상 또는 발코니",
    "옥상·발코니": "옥상 또는 발코니",
    "Indoor": "실내",
    "indoor": "실내",
    "Outdoor": "야외",
    "outdoor": "야외",
    "Rooftop": "옥상 또는 발코니",
    "rooftop": "옥상 또는 발코니",
    "meanwhile": "Meanwhile",
    "Meanwhile": "Meanwhile",
}
_OWNER_TYPE_MAP: Dict[str, str] = {
    "공공": "공공",
    "민간": "민간",
    "공동소유": "공동소유",
    "불명확": "불명확",
    "Public": "공공",
    "public": "공공",
    "Private": "민간",
    "private": "민간",
    "Community-Owned": "공동소유",
    "community-owned": "공동소유",
    "Community Owned": "공동소유",
    "community owned": "공동소유",
}
_ENTRY_METHOD_MAP: Dict[str, str] = {
    "FREE_ENTRY": "자유출입",
    "SEPARATE_NOTICE": "별도공지",
}
_APPROVAL_METHOD_MAP: Dict[str, str] = {
    "IMMEDIATE": "바로출입",
    "CONDITIONAL_CHECK": "조건부 확인",
    "DELIBERATION_REQUIRED": "숙의 필요",
}
_OPERATION_PERIOD_MAP: Dict[str, str] = {
    "ALWAYS": "상시",
    "SPECIFIC": "특정기간",
}


def _normalize_fee_type_value(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    lowered = text.lower().replace(" ", "").replace("_", "").replace("-", "")
    mapping = {
        "free": "무료",
        "무료": "무료",
        "paid": "유료",
        "유료": "유료",
        "charge": "유료",
        "charged": "유료",
        "donation": "기부",
        "기부": "기부",
    }
    return mapping.get(lowered, text)


def _to_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value if v is not None and str(v).strip()]
    if isinstance(value, str):
        v = value.strip()
        return [v] if v else []
    return []


def _as_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "y"}:
            return True
        if lowered in {"false", "0", "no", "n"}:
            return False
    return None


def _first_non_empty(*values: Any) -> Any:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _to_int_or_none(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        if isinstance(value, str) and not value.strip():
            return None
        return int(float(value))
    except Exception:
        return None


def _to_public_url_from_key(key: str) -> str:
    if key.startswith("http://") or key.startswith("https://"):
        return key
    base = (config.AWS_S3_PUBLIC_BASE_URL or "").strip()
    if base:
        return f"{base.rstrip('/')}/{key.lstrip('/')}"
    bucket = (config.AWS_S3_BUCKET_NAME or "").strip()
    return f"https://{bucket}.s3.ap-northeast-2.amazonaws.com/{key.lstrip('/')}"


def _select_active_rule_set(space: Space) -> Any | None:
    rule_sets = getattr(space, "space_rule_sets", None) or []
    alive = [rs for rs in rule_sets if getattr(rs, "deleted_at", None) is None]
    if not alive:
        return None
    actives = [rs for rs in alive if bool(getattr(rs, "is_active", False))]
    target = actives[0] if actives else alive[0]
    for candidate in (actives if actives else alive):
        if getattr(candidate, "id", 0) > getattr(target, "id", 0):
            target = candidate
    return target


def _extract_noise_policy(admin_rules: dict[str, Any], space_infos: dict[str, Any]) -> tuple[Optional[int], Optional[str], list[str]]:
    noise_obj = admin_rules.get("noise")
    if not isinstance(noise_obj, dict):
        noise_obj = {}
    noise_settings = space_infos.get("noise_settings")
    if not isinstance(noise_settings, dict):
        noise_settings = {}

    allowed_decibel_raw = _first_non_empty(
        admin_rules.get("allowed_decibel"),
        admin_rules.get("noise"),
        noise_obj.get("allowed_decibel"),
        noise_obj.get("decibel"),
        noise_settings.get("allowed_decibel"),
        noise_settings.get("decibel"),
    )
    allowed_decibel = _to_int_or_none(allowed_decibel_raw)

    quiet_hours = _first_non_empty(
        admin_rules.get("quiet_hours"),
        admin_rules.get("quietHours"),
        admin_rules.get("quiet_time"),
        admin_rules.get("quietTime"),
        noise_obj.get("quiet_hours"),
        noise_settings.get("quiet_hours"),
        noise_settings.get("quiet_time"),
    )
    quiet_hours_value = str(quiet_hours) if quiet_hours is not None else None

    restricted_equipment = display_label_list(
        _first_non_empty(
            admin_rules.get("restricted_equipment"),
            admin_rules.get("restricted_devices"),
            admin_rules.get("restricted_equipment_types"),
            noise_obj.get("restricted_equipment"),
            noise_obj.get("restricted_devices"),
            noise_settings.get("restricted_equipment"),
            noise_settings.get("restricted_devices"),
            noise_settings.get("restricted_devices_tags"),
        ),
        EQUIPMENT_LABELS,
    )

    # 정책이 문자열로만 저장된 경우(예: "허용 최대 데시벨: 50db / 정숙 시간: 21:00-09:00")를 보정한다.
    if allowed_decibel is None:
        noise_policy_text = _first_non_empty(
            admin_rules.get("noise_policy"),
            admin_rules.get("noisePolicy"),
            noise_obj.get("policy"),
            noise_settings.get("policy"),
        )
        if noise_policy_text is not None:
            text = str(noise_policy_text)
            match = re.search(r"(\d{2,3})\s*db", text, flags=re.IGNORECASE)
            if match:
                allowed_decibel = _to_int_or_none(match.group(1))
            if quiet_hours_value is None:
                time_match = re.search(r"(\d{1,2}:\d{2}\s*[-~]\s*\d{1,2}:\d{2})", text)
                if time_match:
                    quiet_hours_value = time_match.group(1).replace(" ", "")

    return allowed_decibel, quiet_hours_value, restricted_equipment


def _normalize_admin_rules_for_apind(admin_rules: dict[str, Any]) -> dict[str, Any]:
    """Return a 260424-aligned APIND admin_rules copy.

    User-editable lists are intentionally preserved in Korean/raw text because
    SPACE-R-03/R-04 allow custom item addition.
    """
    normalized = normalize_rule_display_values(admin_rules)
    cleanup_items = _to_str_list(
        _first_non_empty(
            normalized.get("cleanup_items"),
            normalized.get("cleanupItems"),
            normalized.get("cleanup_equipment"),
        )
    )
    if cleanup_items:
        normalized["cleanup_items"] = cleanup_items
    normalized.pop("cleanupItems", None)
    normalized.pop("cleanup_equipment", None)

    activity_tags = _to_str_list(_first_non_empty(normalized.get("activity_tags"), normalized.get("outcome_keywords")))
    if activity_tags:
        normalized["activity_tags"] = activity_tags

    food_policy_code = _first_non_empty(normalized.get("food_policy_code"), normalized.get("foodPolicyCode"))
    if food_policy_code:
        normalized["food_policy_code"] = str(food_policy_code)
    normalized.pop("foodPolicyCode", None)

    alcohol_policy_code = _first_non_empty(normalized.get("alcohol_policy_code"), normalized.get("alcoholPolicyCode"))
    if alcohol_policy_code:
        normalized["alcohol_policy_code"] = str(alcohol_policy_code)
    normalized.pop("alcoholPolicyCode", None)

    # These were old search/filter helpers, not fields in the 260424 SPACE-R flow.
    normalized.pop("activity_purpose", None)
    normalized.pop("activityPurpose", None)
    normalized.pop("additional_filter", None)
    normalized.pop("additionalFilter", None)

    operation_hours = _first_non_empty(normalized.get("operation_hours"), normalized.get("operationHours"))
    if isinstance(operation_hours, dict):
        day_labels = {
            "monday": "월", "mon": "월", "월요일": "월", "월": "월",
            "tuesday": "화", "tue": "화", "화요일": "화", "화": "화",
            "wednesday": "수", "wed": "수", "수요일": "수", "수": "수",
            "thursday": "목", "thu": "목", "목요일": "목", "목": "목",
            "friday": "금", "fri": "금", "금요일": "금", "금": "금",
            "saturday": "토", "sat": "토", "토요일": "토", "토": "토",
            "sunday": "일", "sun": "일", "일요일": "일", "일": "일",
        }
        ordered_days = ["월", "화", "수", "목", "금", "토", "일"]
        values_by_day: dict[str, str] = {}
        for raw_day, raw_hours in operation_hours.items():
            if raw_hours is None or not str(raw_hours).strip():
                continue
            day = day_labels.get(str(raw_day).strip().lower(), str(raw_day).strip())
            values_by_day[day] = str(raw_hours).strip()
        ordered_pairs = [(day, values_by_day[day]) for day in ordered_days if day in values_by_day]
        ordered_pairs.extend((day, value) for day, value in values_by_day.items() if day not in ordered_days)
        normalized["operation_hours"] = ", ".join(f"{day} {hours}" for day, hours in ordered_pairs) or "운영시간 정보 없음"
    normalized.pop("operationHours", None)
    return normalized


def _extract_cleanup_required(admin_rules: dict[str, Any], space_infos: dict[str, Any]) -> Optional[bool]:
    management_settings = space_infos.get("management_settings")
    if not isinstance(management_settings, dict):
        management_settings = {}
    return _as_bool(
        _first_non_empty(
            admin_rules.get("cleanup_photo_required"),
            management_settings.get("cleanup_photo_required"),
        )
    )


def _build_photo_url(space: Space) -> Optional[str]:
    images = getattr(space, "space_images", None) or []
    active = [img for img in images if getattr(img, "deleted_at", None) is None and getattr(img, "key", None)]
    if not active:
        return None
    active.sort(key=lambda x: getattr(x, "sort", 0))
    key = str(active[0].key)
    return _to_public_url_from_key(key)


def our_search_params_to_api_and_d(
    q: Optional[str] = None,
    limit: int = 5,
    space_type: Optional[str] = None,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    distance_km: Optional[float] = None,
    purpose: Optional[List[str]] = None,
    has_parking: bool = False,
    pet_friendly: bool = False,
    has_power_outlet: bool = False,
) -> tuple[str, Optional[dict], int]:
    """
    우리 검색 파라미터 -> API&D SpaceSearchRequest (query, filters, top_k).
    filters: lat, lng, distance, space_type[], activity_purpose[], additional_filter[]
    """
    query = (q or "").strip() or " "
    filters: Optional[Dict[str, Any]] = None

    def ensure_filters() -> Dict[str, Any]:
        nonlocal filters
        if filters is None:
            filters = {}
        return filters

    if space_type and space_type.strip():
        st = space_type.strip()
        mapped = _SPACE_TYPE_TO_API_AND_D.get(st) or (st if st in ("indoor", "outdoor", "rooftop") else None)
        if mapped:
            ensure_filters()["space_type"] = [mapped]

    if latitude is not None and longitude is not None:
        ensure_filters()["lat"] = float(latitude)
        ensure_filters()["lng"] = float(longitude)
    if distance_km is not None and distance_km > 0:
        ensure_filters()["distance"] = float(distance_km)

    if purpose:
        activity_purpose = []
        for purpose_value in purpose:
            if not purpose_value or not isinstance(purpose_value, str):
                continue
            purpose_text = purpose_value.strip()
            mapped = _PURPOSE_TO_API_AND_D.get(purpose_text) or (
                purpose_text if purpose_text in ("meeting", "cooking", "rest", "party") else None
            )
            if mapped and mapped not in activity_purpose:
                activity_purpose.append(mapped)
        if activity_purpose:
            ensure_filters()["activity_purpose"] = activity_purpose

    additional_filter: List[str] = []
    if has_parking:
        additional_filter.append("parking")
    if has_power_outlet:
        additional_filter.append("outlet")
    if pet_friendly:
        additional_filter.append("pet")
    if additional_filter:
        ensure_filters()["additional_filter"] = additional_filter

    top_k = min(max(1, limit), 20)
    return query, filters, top_k


def api_and_d_search_result_to_our_item(api_and_d_result: dict, our_space: Optional[Space] = None) -> dict:
    """
    API&D SpaceResult 한 건(식별자 space_id) -> 우리 SpaceResponse 형태의 dict.
    our_space가 있으면 SpaceResponse.model_validate(our_space) 반환.
    """
    space_id = api_and_d_result.get("space_id") or ""
    name = api_and_d_result.get("name")
    address = api_and_d_result.get("address")
    capacity = api_and_d_result.get("capacity")
    space_type = api_and_d_result.get("space_type")
    lat = api_and_d_result.get("latitude")
    lng = api_and_d_result.get("longitude")
    score = api_and_d_result.get("score")
    content = api_and_d_result.get("content")

    if our_space:
        from app.schemas.spaces import SpaceResponse
        from app.services.event_payment_service import space_pricing_response_fields

        return SpaceResponse.model_validate(our_space).model_copy(
            update=space_pricing_response_fields(our_space)
        ).model_dump(by_alias=True)

    coordinate = None
    if lat is not None and lng is not None:
        coordinate = {"lat": float(lat), "lng": float(lng)}

    return {
        "id": 0,
        "space_id": space_id,
        "status": "completed",
        "name": name or "",
        "space_type": space_type or "",
        "space_type_description": None,
        "owner_type": None,
        "address": address or "",
        "zip_code": None,
        "address_detail": None,
        "coordinate": coordinate,
        "access_type": None,
        "min_capacity": None,
        "max_capacity": capacity,
        "area_size": None,
        "amenities": [],
        "basic_amenities_quantity": None,
        "accessibility": [],
        "sensors": {},
        "access_frequency": None,
        "opening_hours": None,
        "opening_hours_summary": None,
        "fee_type": None,
        "fee_policy": None,
        "fee_duration": None,
        "fee_time_unit": None,
        "fee_amount": None,
        "fee_amount_unit": None,
        "booking_policy": None,
        "max_mins_per_use": None,
        "min_mins_per_use": None,
        "rating": float(score) if score is not None else 0.0,
        "memory_narrative": content,
        "floor_info": None,
        "governance_mode": None,
        "land_use_type": None,
        "neighbor_sensitivity": None,
        "safety_equipment_level": None,
        "building_condition": None,
        "fire_ventilation_level": None,
        "complaint_count_in_12m": None,
        "incident_count_in_12m": None,
        "operation_schedule": None,
        "safety_info": None,
        "noise_settings": None,
        "management_settings": None,
        "pricing_settings": None,
        "space_infos": None,
        "operation_period_type": None,
        "operation_start_date": None,
        "operation_end_date": None,
        "entry_method": None,
        "entry_notice": None,
        "entry_notice_start_date": None,
        "entry_notice_end_date": None,
        "approval_method": None,
        "approval_conditions_keywords": None,
        "safety_equipment_score": None,
        "building_condition_score": None,
        "fire_ventilation_score": None,
        "assets": [],
        "characteristics": [],
        "temporal_patterns": [],
        "outcome_affordances": [],
        "governance_modes": [],
        "norms": [],
    }


def our_space_to_api_and_d_create_payload(space: Space) -> dict:
    """
    우리 Space(ORM) -> API&D SpaceCreateRequest.
    API&D에 없는 필드는 보내지 않음.
    """
    coord = space.coordinate if isinstance(space.coordinate, dict) else {}
    # 좌표 키는 기존 lat/lng 뿐 아니라 latitude/longitude 케이스도 허용한다.
    lat = _first_non_empty(coord.get("lat"), coord.get("latitude"))
    lng = _first_non_empty(coord.get("lng"), coord.get("longitude"))
    space_infos = space.space_infos if isinstance(space.space_infos, dict) else {}

    rule_set = _select_active_rule_set(space)
    admin_rules = rule_set.admin_rules if rule_set and isinstance(rule_set.admin_rules, dict) else {}

    payload: Dict[str, Any] = {
        "name": (space.name or "").strip() or "공간",
        "address": (space.address or "").strip() or "(주소)",
        "space_type": _SPACE_TYPE_VALUE_MAP.get((space.space_type or "").strip(), (space.space_type or "").strip() or "실내"),
    }

    ownership_type = _OWNER_TYPE_MAP.get((space.owner_type or "").strip(), (space.owner_type or "").strip() or None)
    if ownership_type:
        payload["ownership_type"] = ownership_type
    if space.space_type_description:
        payload["space_type_description"] = space.space_type_description

    photo_url = _build_photo_url(space)
    if photo_url:
        payload["photo_url"] = photo_url

    if space.memory_narrative:
        payload["story"] = space.memory_narrative

    capacity_obj = admin_rules.get("capacity") if isinstance(admin_rules.get("capacity"), dict) else {}
    min_capacity = _first_non_empty(
        space.min_capacity,
        admin_rules.get("min_capacity"),
        admin_rules.get("minimum_capacity"),
        capacity_obj.get("min"),
        capacity_obj.get("minimum"),
    )
    max_capacity = _first_non_empty(
        space.max_capacity,
        admin_rules.get("max_capacity"),
        admin_rules.get("maximum_capacity"),
        capacity_obj.get("max"),
        capacity_obj.get("maximum"),
    )
    min_capacity_value = _to_int_or_none(min_capacity)
    max_capacity_value = _to_int_or_none(max_capacity)
    if min_capacity_value is not None:
        payload["min_capacity"] = min_capacity_value
    if max_capacity_value is not None:
        payload["max_capacity"] = max_capacity_value
    if lat is not None:
        try:
            payload["latitude"] = float(lat)
        except Exception:
            pass
    if lng is not None:
        try:
            payload["longitude"] = float(lng)
        except Exception:
            pass

    pricing_settings = space_infos.get("pricing_settings")
    if not isinstance(pricing_settings, dict):
        pricing_settings = {}
    pricing_rule = admin_rules.get("pricing") if isinstance(admin_rules.get("pricing"), dict) else {}
    fee_type_raw = _first_non_empty(
        "무료" if pricing_rule.get("is_free") is True else None,
        "유료" if pricing_rule.get("is_free") is False or pricing_rule.get("base_fee_per_hour") is not None else None,
        pricing_rule.get("fee_type"),
        pricing_rule.get("feeType"),
        space.fee_policy,
        pricing_settings.get("fee_type"),
        pricing_settings.get("feePolicy"),
        pricing_settings.get("pricing_type"),
    )
    fee_amount_raw = _first_non_empty(
        pricing_rule.get("base_fee_per_hour"),
        pricing_rule.get("baseFeePerHour"),
        pricing_rule.get("usage_fee"),
        space.fee_amount,
        pricing_settings.get("fee_amount"),
        pricing_settings.get("usage_fee"),
        pricing_settings.get("price"),
        pricing_settings.get("amount"),
    )
    fee_type_text = _normalize_fee_type_value(fee_type_raw)
    if fee_type_text is not None:
        payload["fee_type"] = fee_type_text
        if fee_type_text == "무료" and fee_amount_raw is None:
            payload["usage_fee"] = 0
    fee_amount_value = _to_int_or_none(fee_amount_raw)
    if fee_amount_value is not None:
        payload["usage_fee"] = fee_amount_value

    operation_period_raw = _first_non_empty(
        admin_rules.get("operation_period"),
        admin_rules.get("operationPeriod"),
        admin_rules.get("operation_period_type"),
        admin_rules.get("operationPeriodType"),
        space.operation_period_type,
    )
    operation_period = _OPERATION_PERIOD_MAP.get(str(operation_period_raw or "").strip(), str(operation_period_raw or "").strip() or None)
    if operation_period:
        payload["operation_period"] = operation_period

    operation_hours = _first_non_empty(
        admin_rules.get("operation_hours"),
        admin_rules.get("operationHours"),
        admin_rules.get("time"),
        getattr(space, "opening_hours_summary", None),
    )
    if operation_hours:
        # Weekly registration submits a weekday map. APIND's existing field is
        # textual, so use the persisted display summary instead of Python's
        # dict representation.
        if isinstance(operation_hours, dict):
            payload["operation_hours"] = str(getattr(space, "opening_hours_summary", "") or "운영시간 정보 없음")
        else:
            payload["operation_hours"] = str(operation_hours)

    entry_method_raw = _first_non_empty(admin_rules.get("entry_method"), admin_rules.get("entryMethod"), space.entry_method)
    entry_method = _ENTRY_METHOD_MAP.get(str(entry_method_raw or "").strip(), str(entry_method_raw or "").strip() or None)
    if entry_method:
        payload["entry_method"] = entry_method

    entry_notice = _first_non_empty(
        admin_rules.get("entry_notice"),
        admin_rules.get("entryNotice"),
        admin_rules.get("separate_entry_notice"),
        admin_rules.get("separateEntryNotice"),
        getattr(space, "entry_notice", None),
    )
    if entry_notice:
        payload["entry_notice"] = str(entry_notice)

    approval_method_raw = _first_non_empty(admin_rules.get("approval_method"), admin_rules.get("approvalMethod"), space.approval_method)
    approval_method = _APPROVAL_METHOD_MAP.get(str(approval_method_raw or "").strip(), str(approval_method_raw or "").strip() or None)
    if approval_method:
        payload["approval_method"] = approval_method

    if space.max_mins_per_use is not None and space.max_mins_per_use > 0:
        payload["max_usage_hours"] = round(float(space.max_mins_per_use) / 60.0, 2)

    reservation_unit = None
    if isinstance(space.booking_policy, dict):
        reservation_unit = _first_non_empty(space.booking_policy.get("reservation_unit"), space.booking_policy.get("unit"))
    if reservation_unit:
        payload["reservation_unit"] = str(reservation_unit)

    food_policy = _first_non_empty(admin_rules.get("food_policy"), admin_rules.get("food"), admin_rules.get("food_beverage_cost"))
    if food_policy is not None:
        payload["food_policy"] = str(food_policy)
    food_policy_code = _first_non_empty(admin_rules.get("food_policy_code"), admin_rules.get("foodPolicyCode"))
    if food_policy_code is not None:
        payload["food_policy_code"] = str(food_policy_code)

    alcohol_policy = _first_non_empty(admin_rules.get("alcohol_policy"), admin_rules.get("alcohol"), admin_rules.get("alcohol_rules"))
    if alcohol_policy is not None:
        payload["alcohol_policy"] = str(alcohol_policy)
    alcohol_policy_code = _first_non_empty(admin_rules.get("alcohol_policy_code"), admin_rules.get("alcoholPolicyCode"))
    if alcohol_policy_code is not None:
        payload["alcohol_policy_code"] = str(alcohol_policy_code)

    allowed_decibel, quiet_hours, restricted_equipment = _extract_noise_policy(admin_rules, space_infos)
    if allowed_decibel is not None:
        payload["allowed_decibel"] = allowed_decibel
    if quiet_hours:
        payload["quiet_hours"] = quiet_hours
    if restricted_equipment:
        payload["restricted_equipment"] = restricted_equipment

    provided_equipment = display_label_list(admin_rules.get("provided_equipment"), EQUIPMENT_LABELS)
    if provided_equipment:
        payload["provided_equipment"] = provided_equipment

    activity_tags = _to_str_list(_first_non_empty(admin_rules.get("activity_tags"), admin_rules.get("outcome_keywords")))
    if activity_tags:
        payload["activity_tags"] = activity_tags

    if admin_rules:
        payload["admin_rules"] = _normalize_admin_rules_for_apind(admin_rules)

    outcome_description = _first_non_empty(
        getattr(rule_set, "outcome_description", None) if rule_set else None,
        admin_rules.get("outcome_description"),
    )
    if outcome_description is not None:
        payload["outcome_description"] = str(outcome_description)

    return payload


def our_space_to_api_and_d_update_payload(space: Space) -> dict:
    """우리 Space -> API&D SpaceUpdateRequest. API&D 식별자는 space_id."""
    return our_space_to_api_and_d_create_payload(space)
