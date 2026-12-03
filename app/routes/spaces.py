from app.services.space_provider_availability_service import provider_available, space_readable
from app.services.moderation_visibility_service import suppress_personal_summary
from app.services import provider_management_service as provider_management
from app.services.request_diagnostics import measure

from fastapi import APIRouter, HTTPException, Depends, Query, UploadFile, File, Form, BackgroundTasks, Request, Header
import logging
import traceback
import uuid
import json
import re
import math
from copy import deepcopy
from functools import cache
from collections import Counter
from datetime import date, datetime, timezone, time, timedelta
from typing import Any, Literal
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import or_, select, func
from sqlalchemy.exc import IntegrityError, DataError, StatementError
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from ..schemas.spaces import (
    SPACE_CREATE_FIELD_TABLE_DESCRIPTION,
    SPACE_RULE_FIELD_TABLE_DESCRIPTION,
    normalize_coordinate_payload,
    normalize_null_literals,
    SpaceCreateRequest,
    SpaceCreateResponse,
    SpaceResponse,
    SpaceListResponse,
    SpaceFeedbackEventItem,
    SpaceFeedbackEventSummary,
    SpaceFeedbackExperienceSummary,
    SpaceFeedbackReviewItem,
    SpaceFeedbackReviewListResponse,
    SpaceProfileSummaryResponse,
    SpaceRuleSetCreateRequest,
    SpaceRuleSetResponse,
    SpaceRuleSetHistoryResponse,
    SpaceRuleSetHistoryListResponse,
    SpaceRuleChangeComparisonItem,
    SpaceRuleChangeDecisionRequest,
    SpaceRuleChangeDecisionResponse,
    SpaceRuleChangeImpactCounts,
    SpaceRuleChangeLogDetailResponse,
    SpaceRuleChangeLogItem,
    SpaceRuleChangeLogListResponse,
    SpaceOwnerRuleChangeProposalItem,
    SpaceOwnerRuleChangeProposalListResponse,
    SpaceRuleChangeProposalDetailResponse,
    SpaceRuleChangeProposalListResponse,
    SpaceRuleChangeProposalSummary,
    SpaceRuleRevision,
    SpaceOwnerSummary,
    SpacePeerGroupSummary,
    WeeklyOperatingScheduleRequest,
    SpaceCalendarBlockRequest,
    SpaceCalendarEntryResponse,
    SpaceCalendarListResponse,
    SpaceAvailabilityResponse,
    SpaceOccupiedWindow,
    SpaceOccupiedWindowsResponse,
)
from ..models.spaces import Space
from ..models.events import Event
from ..models.space_calendar_entries import SpaceCalendarEntry
from ..models.apind_rule_change_proposals import ApindRuleChangeProposal
from ..models.event_deliberations import EventDeliberation
from ..models.event_review_summaries import EventReviewSummaryCache
from ..models.event_reviews import EventReview
from ..models.space_rule_sets import SpaceRuleSet
from ..models.space_rule_set_histories import SpaceRuleSetHistory
from ..models.space_images import SpaceImage
from ..models.characteristics import SpaceCharacteristic
from ..models.temporal_patterns import SpaceTemporalPattern
from ..models.outcome_affordances import SpaceOutcomeAffordance
from ..models.governance_modes import SpaceGovernanceMode
from ..models.norms import SpaceNorm
from ..models.users import User
from ..models.peer_groups import PeerGroup
from ..models.peer_group_members import PeerGroupMember
from ..config.db import AsyncSessionLocal, get_async_db
from ..config.base_config import config
from ..routes.users import get_user_from_token, get_user_from_token_optional
from ..constants.response_codes import ResponseCodes, message_with_code
from ..i18n.messages import normalize_locale
from ..services import api_and_d_client, api_and_d_mapper, kakao_map_client
from ..services.did_business_service import issue_space_ownership_proof, revoke_space_ownership_proof, verify_space_ownership_proof
from ..services.rule_change_apind_service import (
    APIND_DECISION_TO_DML_STATUS,
    add_rule_change_workflow_log,
    fetch_and_store_current_for_space,
    fetch_and_store_current_for_spaces,
    send_decision_callback,
)
from ..services.space_sync_service import sync_space_to_apind
from ..services.deep_link_service import space_link_pair
from ..services.review_summary_apind_service import REVIEW_TYPE_SPACE
from ..utils.file_util import S3FileUtil
from ..utils.display_labels import EQUIPMENT_LABELS, display_label_list, normalize_rule_display_values
from ..services.space_calendar_service import (
    HOLIDAY_ENTRY,
    OWNER_BLOCK_ENTRY,
    as_utc_naive,
    conflict_occupancy_details,
    find_calendar_conflict,
    is_cancelled_event_booking,
    list_occupied_windows,
    schedule_availability_code,
    space_zone,
    validate_weekly_schedule,
)

from app.services import operating_history_service as operating_history

logger = logging.getLogger(__name__)


_COORDINATE_DEBUG_KEYS = (
    "coordinate",
    "lat",
    "lng",
    "latitude",
    "longitude",
    "coordinate.lat",
    "coordinate.lng",
    "coordinate.latitude",
    "coordinate.longitude",
    "coordinate[lat]",
    "coordinate[lng]",
    "coordinate[latitude]",
    "coordinate[longitude]",
)

router = APIRouter(prefix="/spaces")

# 최종 저장 시 검증할 필수 필드
SPACE_REQUIRED_FIELDS = ["name", "owner_type", "space_type", "space_type_description", "address", "address_detail"]
SPACE_REQUIRED_FIELD_LABELS = {
    "name": "장소 이름",
    "owner_type": "공간 소유 구분",
    "space_type": "공간 유형",
    "space_type_description": "공간 유형 설명",
    "address": "기본 주소",
    "address_detail": "상세 주소",
    "image_files": "공간 사진",
}

# 공간 상태: draft(임시저장 + 규칙 미완료), completed(규칙까지 완료)
SPACE_STATUS_ALLOW_EDIT = ("draft", "completed")  # 공간 정보 수정 가능
SPACE_STATUS_ALLOW_RULE_EDIT = ("draft", "completed")
SPACE_STATUS_PRIVATE = ("draft",)  # 공개 조회에서 숨길 상태
ALLOWED_SPACE_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/heic", "image/heif"}
MAX_SPACE_IMAGE_SIZE = 15 * 1024 * 1024


def _validate_required_for_final(request: SpaceCreateRequest) -> list[str]:
    """status=completed 시 필수 필드 검증. 누락된 필드명 목록 반환 (빈 목록이면 통과)."""
    missing = []
    for key in SPACE_REQUIRED_FIELDS:
        val = getattr(request, key, None)
        if val is None or (isinstance(val, str) and not val.strip()):
            missing.append(key)
    return missing


def _format_missing_fields_content(missing_fields: list[str]) -> str:
    labels = [SPACE_REQUIRED_FIELD_LABELS.get(field, field) for field in missing_fields]
    return f"필수 항목이 누락되었습니다: {', '.join(labels)}"


def _normalize_address_for_duplicate_check(address: str | None) -> str:
    if not address:
        return ""
    return re.sub(r"\s+", " ", address).strip().lower()


async def _has_duplicate_completed_address(
    session: AsyncSession,
    *,
    address: str | None,
    address_detail: str | None,
    exclude_space_id: int | None = None,
) -> bool:
    normalized = _normalize_address_for_duplicate_check(address)
    normalized_detail = _normalize_address_for_duplicate_check(address_detail)
    if not normalized or not normalized_detail:
        return False

    stmt = select(Space.id).where(
        Space.deleted_at.is_(None),
        Space.status == "completed",
        func.lower(func.trim(Space.address)) == normalized,
        func.lower(func.trim(Space.address_detail)) == normalized_detail,
    )
    if exclude_space_id is not None:
        stmt = stmt.where(Space.id != exclude_space_id)

    result = await session.execute(stmt.limit(1))
    return result.scalar_one_or_none() is not None


def _safe_payload_keys(payload: dict[str, Any]) -> list[str]:
    return sorted(str(key) for key in payload.keys())


def _coordinate_log_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _coordinate_log_value(item) for key, item in value.items() if str(key) in {"lat", "lng", "latitude", "longitude", "source"}}
    if isinstance(value, list):
        return [_coordinate_log_value(item) for item in value[:3]]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    text = str(value)
    return text if len(text) <= 200 else f"{text[:200]}..."


def _coordinate_debug_snapshot(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {"payload_type": type(payload).__name__}

    coordinate_related = {
        key: _coordinate_log_value(payload.get(key))
        for key in _COORDINATE_DEBUG_KEYS
        if key in payload
    }
    normalized = normalize_coordinate_payload(payload)
    normalized_coordinate = normalized.get("coordinate") if isinstance(normalized, dict) else None

    return {
        "space_name": payload.get("name"),
        "payload_keys": _safe_payload_keys(payload),
        "coordinate_related": coordinate_related,
        "coordinate_type": type(payload.get("coordinate")).__name__ if "coordinate" in payload else None,
        "normalized_coordinate": _coordinate_log_value(normalized_coordinate),
    }


def _log_space_coordinate_request(source: str, payload: Any, *, content_type: str | None = None) -> None:
    logger.info(
        "[SPACE_COORDINATE_REQUEST] source=%s content_type=%s snapshot=%s",
        source,
        content_type,
        _coordinate_debug_snapshot(payload),
    )


def _parse_space_request_data(data: str) -> SpaceCreateRequest:
    try:
        payload = normalize_null_literals(json.loads(data))
        _log_space_coordinate_request("data_json", payload)
        return SpaceCreateRequest.model_validate(payload)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "SPACE_INVALID_MULTIPART_DATA", "content": f"data 필드는 유효한 JSON 문자열이어야 합니다. ({exc.msg})"},
        ) from exc


def _coerce_form_scalar(raw: str):
    value = raw.strip()
    lowered = value.lower()
    if lowered == "null" or value == '"null"':
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if re.fullmatch(r"-?\d+", value):
        try:
            return int(value)
        except ValueError:
            return value
    if re.fullmatch(r"-?\d+\.\d+", value):
        try:
            return float(value)
        except ValueError:
            return value
    if (
        (value.startswith("{") and value.endswith("}"))
        or (value.startswith("[") and value.endswith("]"))
        or (value.startswith('"') and value.endswith('"'))
    ):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, str):
                parsed_lowered = parsed.strip().lower()
                if parsed_lowered == "null":
                    return None
            return normalize_null_literals(parsed)
        except json.JSONDecodeError:
            return value
    return normalize_null_literals(value)


def _payload_from_multipart_form(form_data) -> dict[str, Any]:
    grouped: dict[str, list[Any]] = {}
    for key, value in form_data.multi_items():
        if key == "data" or isinstance(value, UploadFile):
            continue
        grouped.setdefault(key, []).append(value)

    payload: dict[str, Any] = {}
    for key, values in grouped.items():
        coerced = [_coerce_form_scalar(v) if isinstance(v, str) else v for v in values]
        payload[key] = coerced[0] if len(coerced) == 1 else coerced
    return payload


def _has_valid_coordinate(coordinate: Any) -> bool:
    if not isinstance(coordinate, dict):
        return False
    lat = coordinate.get("lat", coordinate.get("latitude"))
    lng = coordinate.get("lng", coordinate.get("longitude"))
    try:
        if lat is None or lng is None:
            return False
        float(lat)
        float(lng)
        return True
    except (TypeError, ValueError):
        return False


def _normalize_coordinate(coordinate: Any) -> dict[str, Any] | None:
    if not isinstance(coordinate, dict):
        return None
    lat = coordinate.get("lat", coordinate.get("latitude"))
    lng = coordinate.get("lng", coordinate.get("longitude"))
    try:
        if lat is None or lng is None:
            return None
        normalized = dict(coordinate)
        normalized["lat"] = float(lat)
        normalized["lng"] = float(lng)
        normalized.pop("latitude", None)
        normalized.pop("longitude", None)
        return normalized
    except (TypeError, ValueError):
        return None


def _address_candidates_for_coordinate(address: str | None, address_detail: str | None) -> list[str]:
    candidates: list[str] = []

    def add(value: str | None) -> None:
        text = (value or "").strip()
        if text and text not in candidates:
            candidates.append(text)

    address_text = (address or "").strip()
    detail_text = (address_detail or "").strip()
    add(address_text)
    if address_text and detail_text and address_text.endswith(detail_text):
        stripped = address_text[: -len(detail_text)].strip()
        add(stripped)
    if address_text:
        road_match = re.match(r"^(.+?(?:대로|로|길|번길)\s+(?:지하\s+)?\d+(?:-\d+)?)\b", address_text)
        if road_match:
            add(road_match.group(1))
    return candidates


async def _fill_coordinate_from_address_if_needed(request: SpaceCreateRequest, existing_space: Space | None = None) -> None:
    normalized_coordinate = _normalize_coordinate(request.coordinate)
    if normalized_coordinate is not None:
        request.coordinate = normalized_coordinate
        return

    address = request.address if request.address is not None else (existing_space.address if existing_space else None)
    address_detail = request.address_detail if request.address_detail is not None else (existing_space.address_detail if existing_space else None)
    candidates = _address_candidates_for_coordinate(address, address_detail)
    if not candidates:
        return

    last_raw: Any = None
    for address_candidate in candidates:
        lat, lng, raw = await kakao_map_client.address_to_coordinate(address_candidate)
        last_raw = raw
        if lat is None or lng is None:
            continue

        request.coordinate = {"lat": float(lat), "lng": float(lng), "source": "kakao_address"}
        return

    logger.warning("주소 좌표 변환 실패 addresses=%s raw=%s", candidates, last_raw)


async def _parse_space_request_from_http(http_request: Request, data: str | None) -> SpaceCreateRequest:
    """multipart(data) 또는 application/json 본문 모두 허용."""
    if data is not None:
        return _parse_space_request_data(data)

    content_type = (http_request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        try:
            payload = await http_request.json()
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": "SPACE_INVALID_MULTIPART_DATA", "content": f"JSON 본문이 올바르지 않습니다. ({exc.msg})"},
            ) from exc
        try:
            _log_space_coordinate_request("application_json", payload, content_type=content_type)
            return SpaceCreateRequest.model_validate(payload)
        except Exception as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": "INVALID_REQUEST", "content": f"요청 본문 형식이 올바르지 않습니다. ({str(exc)})"},
            ) from exc

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        form_data = await http_request.form()
        data_field = form_data.get("data")
        if isinstance(data_field, str) and data_field.strip():
            return _parse_space_request_data(data_field)
        payload = _payload_from_multipart_form(form_data)
        if payload:
            try:
                _log_space_coordinate_request("multipart_fields", payload, content_type=content_type)
                return SpaceCreateRequest.model_validate(payload)
            except Exception as exc:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "INVALID_REQUEST", "content": f"multipart 필드 형식이 올바르지 않습니다. ({str(exc)})"},
                ) from exc

    raise HTTPException(
        status_code=422,
        detail={"code": "SPACE_INVALID_MULTIPART_DATA", "content": "요청 형식이 올바르지 않습니다. multipart(data JSON) 또는 JSON 본문으로 보내주세요."},
    )


def _extract_space_register_failure_content(exc: Exception, default_content: str) -> str:
    """DB/입력 예외를 FE가 식별 가능한 문구로 변환."""
    raw = str(getattr(exc, "orig", exc) or "")
    raw_lower = raw.lower()
    relation = re.search(r'relation "([^"]+)"', raw, re.IGNORECASE)
    relation_name = relation.group(1) if relation else None

    null_col = re.search(r'null value in column "([^"]+)"', raw, re.IGNORECASE)
    if null_col:
        col = null_col.group(1)
        if relation_name:
            return f"{default_content} (필수 저장 컬럼 누락: {col}, table: {relation_name})"
        return f"{default_content} (필수 저장 컬럼 누락: {col})"

    if "duplicate key value violates unique constraint" in raw_lower:
        return f"{default_content} (중복 데이터 충돌이 발생했습니다. 잠시 후 다시 시도해주세요.)"

    if "invalid input syntax" in raw_lower or "invalid value" in raw_lower:
        return f"{default_content} (요청 값 형식이 올바르지 않습니다.)"

    if raw:
        short = raw[:300]
        return f"{default_content} ({short})"

    return default_content


def _filter_space_image_files(image_files: list[UploadFile] | None) -> list[UploadFile]:
    return [file for file in (image_files or []) if file and file.filename]


async def _upload_space_image_files(image_files: list[UploadFile], user_id: int) -> list[dict[str, Any]]:
    s3 = S3FileUtil()
    uploaded_items: list[dict[str, Any]] = []
    try:
        for index, image_file in enumerate(image_files):
            content_type = (image_file.content_type or "").lower()
            if content_type and content_type not in ALLOWED_SPACE_IMAGE_TYPES:
                raise HTTPException(status_code=400, detail=f"공간 사진 허용 형식: {', '.join(sorted(ALLOWED_SPACE_IMAGE_TYPES))}")
            body = await image_file.read()
            if len(body) > MAX_SPACE_IMAGE_SIZE:
                raise HTTPException(status_code=400, detail="공간 사진은 파일당 15MB 이하만 업로드할 수 있습니다.")
            file_key = s3.generate_file_key(image_file.filename or f"space_image_{index}", "space_image", str(user_id))
            result = s3.upload_file_bytes(file_key, body, image_file.content_type or "image/jpeg")
            uploaded_items.append({"key": result["file_key"], "type": "image", "sort": index})
        return uploaded_items
    except Exception:
        for item in uploaded_items:
            try:
                s3.delete_file(item["key"])
            except Exception:
                logger.warning("업로드 실패 후 공간 이미지 정리 실패: key=%s", item["key"])
        raise


async def _replace_space_images(session: AsyncSession, space: Space, uploaded_items: list[dict[str, Any]]) -> None:
    # NOTE:
    # Avoid async lazy-load via `space.space_images` here.
    # On multipart upload flow this triggered MissingGreenlet in ECS.
    existing_images_stmt = select(SpaceImage).where(
        SpaceImage.space_id == space.id,
        SpaceImage.deleted_at.is_(None),
    )
    existing_images_result = await session.execute(existing_images_stmt)
    existing_images = list(existing_images_result.scalars().all())
    now = datetime.utcnow()
    for image in existing_images:
        image.deleted_at = now
        image.updated_at = now

    for item in uploaded_items:
        session.add(
            SpaceImage(
                space_id=space.id,
                type=str(item["type"]),
                key=str(item["key"]),
                sort=int(item["sort"]),
                created_at=now,
                updated_at=now,
            )
        )


def _space_has_active_images(space: Space) -> bool:
    return any(image.deleted_at is None for image in (space.space_images or []))


def _is_s3_managed_key(key: str) -> bool:
    normalized = key.strip()
    if not normalized:
        return False
    # 외부 URL은 제외: "우리 S3 업로드 이미지"만 노출
    if normalized.startswith("http://") or normalized.startswith("https://"):
        return False
    return True


@cache
def _space_asset_signer() -> S3FileUtil:
    return S3FileUtil()


def _space_asset_url_from_key(key: str) -> str:
    if not _is_s3_managed_key(key):
        return ""
    base = (config.AWS_S3_PUBLIC_BASE_URL or "").strip()
    if base:
        return f"{base.rstrip('/')}/{key.lstrip('/')}"
    # 공개 base URL이 없으면 presigned URL로 접근 가능하게 반환
    return _space_asset_signer().generate_download_presigned_url(key, expires_in=60 * 60 * 12)


def _space_assets_payload(space: Space) -> list[dict[str, Any]]:
    assets: list[dict[str, Any]] = []
    for image in (space.space_images or []):
        if image.deleted_at is not None or not image.key:
            continue
        key = str(image.key)
        # 목록/지도 응답마다 S3 HeadObject를 호출하면 공간 수 x 이미지 수만큼
        # 외부 왕복이 발생한다. 객체 존재 확인은 업로드/관리 작업에서만 수행하고,
        # 조회 API는 저장된 키로 바로 접근 URL을 만든다.
        resolved_url = _space_asset_url_from_key(key)
        if not resolved_url:
            continue
        assets.append(
            {
                "type": image.type,
                "key": key,
                "url": resolved_url,
            }
        )
    return assets


def _extract_space_lat_lng(space: Space) -> tuple[float, float] | None:
    coordinate = getattr(space, "coordinate", None)
    if not isinstance(coordinate, dict):
        return None
    lat = coordinate.get("lat")
    lng = coordinate.get("lng")
    try:
        if lat is None or lng is None:
            return None
        return float(lat), float(lng)
    except (TypeError, ValueError):
        return None


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(d_lon / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return r * c


def _map_bounds(
    sw_lat: float | None,
    sw_lng: float | None,
    ne_lat: float | None,
    ne_lng: float | None,
) -> tuple[float, float, float, float] | None:
    values = [sw_lat, sw_lng, ne_lat, ne_lng]
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_MAP_BOUNDS",
                "content": "지도 화면 범위 검색은 sw_lat, sw_lng, ne_lat, ne_lng를 모두 전달해야 합니다.",
            },
        )
    for lat in (sw_lat, ne_lat):
        if lat is None or lat < -90 or lat > 90:
            raise HTTPException(status_code=422, detail={"code": "INVALID_MAP_BOUNDS", "content": "위도는 -90~90 범위여야 합니다."})
    for lng in (sw_lng, ne_lng):
        if lng is None or lng < -180 or lng > 180:
            raise HTTPException(status_code=422, detail={"code": "INVALID_MAP_BOUNDS", "content": "경도는 -180~180 범위여야 합니다."})
    return min(sw_lat, ne_lat), min(sw_lng, ne_lng), max(sw_lat, ne_lat), max(sw_lng, ne_lng)


def _coord_in_bounds(coord: tuple[float, float] | None, bounds: tuple[float, float, float, float] | None) -> bool:
    if bounds is None:
        return True
    if coord is None:
        return False
    south, west, north, east = bounds
    lat, lng = coord
    return south <= lat <= north and west <= lng <= east


def _normalize_space_type_filter(value: str | None) -> str | None:
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    lowered = text.lower().replace("_", " ").replace("-", " ")
    compact = lowered.replace(" ", "")
    if "indoor" in compact or "실내" in compact:
        return "실내"
    if "outdoor" in compact or "실외" in compact or "야외" in compact:
        return "야외"
    if any(keyword in compact for keyword in ("rooftop", "roof", "balcony", "옥상", "루프탑", "발코니")):
        return "옥상"
    mapping = {
        "실외": "야외",
        "야외": "야외",
        "outdoor": "야외",
        "실내": "실내",
        "indoor": "실내",
        "옥상": "옥상",
        "옥상·발코니": "옥상",
        "옥상 또는 발코니": "옥상",
        "rooftop": "옥상",
    }
    return mapping.get(text, mapping.get(text.lower(), text))


def _space_type_matches(space: Space, requested: str | None) -> bool:
    normalized = _normalize_space_type_filter(requested)
    if normalized is None:
        return True
    current = _normalize_space_type_filter(getattr(space, "space_type", None))
    if normalized == "옥상":
        return current == "옥상" or "옥상" in str(getattr(space, "space_type", ""))
    return current == normalized


def _iter_string_values(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, dict):
        values: list[str] = []
        for key, item in value.items():
            values.extend(_iter_string_values(key))
            values.extend(_iter_string_values(item))
        return values
    if isinstance(value, list):
        values = []
        for item in value:
            values.extend(_iter_string_values(item))
        return values
    return [str(value).strip()] if str(value).strip() else []


def _space_has_local_purpose(space: Space, purposes: list[str]) -> bool:
    if not purposes:
        return True
    info = getattr(space, "space_infos", None)
    values = []
    if isinstance(info, dict):
        for key in ("activity_purpose", "activity_purposes", "purpose", "purposes"):
            if key in info:
                values.extend(_iter_string_values(info.get(key)))
    if not values:
        # 260424 공간/규칙 입력 필드에는 활동 목적 저장 필드가 없어 로컬 DB만으로는 판별하지 않는다.
        return True
    normalized_values = {v.strip().lower() for v in values if v.strip()}
    return any(p.strip().lower() in normalized_values for p in purposes if p.strip())


def _space_has_local_flag(space: Space, *, flag: str) -> bool:
    keywords = {
        "parking": {"parking", "주차", "주차 가능", "filter_parking"},
        "pet": {"pet", "반려동물", "반려동물 동반", "filter_pet"},
        "outlet": {"outlet", "콘센트", "전원", "filter_outlet"},
    }[flag]
    candidate_values = []
    for attr in ("amenities", "accessibility", "space_infos", "basic_amenities_quantity"):
        candidate_values.extend(_iter_string_values(getattr(space, attr, None)))
    lowered = {v.lower() for v in candidate_values}
    return any(keyword.lower() in lowered or any(keyword.lower() in value for value in lowered) for keyword in keywords)


SPACE_DISPLAY_EN_TEXT: dict[str, str] = {
    "실내": "Indoor",
    "야외": "Outdoor",
    "옥상": "Rooftop",
    "옥상·발코니": "Rooftop/Balcony",
    "민간": "Private",
    "공공": "Public",
    "개인": "Individual",
    "불명확": "Unspecified",
    "상시": "Always",
}


def _localize_space_response_item(item: SpaceResponse, locale: str | None = None) -> SpaceResponse:
    if normalize_locale(locale) != "en":
        return item
    if item.space_type:
        item.space_type = SPACE_DISPLAY_EN_TEXT.get(item.space_type, item.space_type)
    if item.owner_type:
        item.owner_type = SPACE_DISPLAY_EN_TEXT.get(item.owner_type, item.owner_type)
    if item.operation_period_label:
        item.operation_period_label = SPACE_DISPLAY_EN_TEXT.get(item.operation_period_label, item.operation_period_label)
    if item.operation_period_display:
        item.operation_period_display = SPACE_DISPLAY_EN_TEXT.get(item.operation_period_display, item.operation_period_display)
    if item.opening_hours_summary:
        item.opening_hours_summary = item.opening_hours_summary.replace("매일", "Daily").replace("상시", "Always")
    return item


def _localize_admin_rules_for_display(admin_rules: dict[str, Any] | None, locale: str | None = None) -> dict[str, Any] | None:
    if normalize_locale(locale) != "en" or not isinstance(admin_rules, dict):
        return admin_rules

    def localize_value(value: Any) -> Any:
        if isinstance(value, str):
            return _rule_value_to_text(value, locale)
        if isinstance(value, list):
            return [localize_value(item) for item in value]
        if isinstance(value, dict):
            return {key: localize_value(item) for key, item in value.items()}
        return value

    return localize_value(deepcopy(admin_rules))


def _space_response_with_distance(space: Space, distance: float | None = None) -> SpaceResponse:
    from app.services.event_payment_service import space_pricing_response_fields
    _normalize_space_response_shape(space)
    space.assets = _space_assets_payload(space)
    item = SpaceResponse.model_validate(space).model_copy(update=space_pricing_response_fields(space))
    item.distance_km = distance
    links = space_link_pair(item.id)
    item.deep_link = links["deep_link"]
    item.universal_link = links["universal_link"]
    item.open_link = links["open_link"]
    return item


def _space_response(space: Space, locale: str | None = None) -> SpaceResponse:
    from app.services.event_payment_service import space_pricing_response_fields
    _normalize_space_response_shape(space)
    space.assets = _space_assets_payload(space)
    item = SpaceResponse.model_validate(space).model_copy(update=space_pricing_response_fields(space))
    links = space_link_pair(item.id)
    item.deep_link = links["deep_link"]
    item.universal_link = links["universal_link"]
    item.open_link = links["open_link"]
    return _localize_space_response_item(item, locale)


def _normalize_space_response_shape(space: Space) -> None:
    if not isinstance(getattr(space, "sensors", None), dict):
        space.sensors = {}
    if getattr(space, "coordinate", None) is not None and not isinstance(space.coordinate, dict):
        space.coordinate = None
    if getattr(space, "opening_hours", None) is not None and not isinstance(space.opening_hours, dict):
        space.opening_hours = None
    if getattr(space, "space_infos", None) is not None and not isinstance(space.space_infos, dict):
        space.space_infos = None


async def _search_local_spaces_response(
    db: AsyncSession,
    *,
    q: str | None,
    limit: int,
    offset: int,
    latitude: float | None = None,
    longitude: float | None = None,
    distance_km: float | None = None,
    bounds: tuple[float, float, float, float] | None = None,
    space_type: str | None = None,
    purpose: list[str] | None = None,
    has_parking: bool = False,
    pet_friendly: bool = False,
    has_power_outlet: bool = False,
    sort: Literal["registered_desc", "created_desc", "distance_asc", "recommended"] = "registered_desc",
) -> SpaceListResponse:
    # ponytail: keep an O(catalog) scalar scan for legacy JSON filter semantics;
    # move these filters to SQL if the lightweight scan becomes a bottleneck.
    stmt = (
        select(
            Space.id, Space.space_type, Space.coordinate, Space.space_infos,
            Space.amenities, Space.accessibility, Space.basic_amenities_quantity,
            Space.rating, Space.created_at,
        )
        .where(Space.deleted_at.is_(None), Space.status == "completed", provider_available())
        .order_by(Space.created_at.desc())
    )

    query_text = (q or "").strip()
    search_mode = bool(
        query_text
        or (space_type and space_type.strip())
        or purpose
        or has_parking
        or pet_friendly
        or has_power_outlet
    )
    effective_distance_km = None if search_mode else distance_km
    if query_text:
        like_expr = f"%{query_text}%"
        stmt = stmt.where(
            or_(
                Space.name.ilike(like_expr),
                Space.address.ilike(like_expr),
                Space.address_detail.ilike(like_expr),
                Space.zip_code.ilike(like_expr),
                Space.space_type.ilike(like_expr),
                Space.space_type_description.ilike(like_expr),
                Space.memory_narrative.ilike(like_expr),
            )
        )

    with measure("space_scan"):
        result = await db.execute(stmt)
        spaces = result.all()

    with measure("space_filter"):
        filtered: list[tuple[Any, float | None]] = []
        for space in spaces:
            if not _space_type_matches(space, space_type):
                continue
            if not _space_has_local_purpose(space, purpose or []):
                continue
            if has_parking and not _space_has_local_flag(space, flag="parking"):
                continue
            if pet_friendly and not _space_has_local_flag(space, flag="pet"):
                continue
            if has_power_outlet and not _space_has_local_flag(space, flag="outlet"):
                continue

            coord = _extract_space_lat_lng(space)
            if not _coord_in_bounds(coord, bounds):
                continue

            calculated_distance: float | None = None
            if latitude is not None and longitude is not None:
                if coord is None:
                    if effective_distance_km is not None or sort == "distance_asc":
                        continue
                else:
                    calculated_distance = round(_haversine_km(latitude, longitude, coord[0], coord[1]), 2)
                    if effective_distance_km is not None and calculated_distance > effective_distance_km:
                        continue
            filtered.append((space, calculated_distance))

        if sort == "distance_asc":
            filtered.sort(
                key=lambda item: (
                    item[1] is None,
                    item[1] if item[1] is not None else float("inf"),
                    item[0].created_at or datetime.min,
                )
            )
        elif sort == "recommended":
            filtered.sort(key=lambda item: (float(item[0].rating or 0), item[0].created_at or datetime.min), reverse=True)
        else:
            filtered.sort(key=lambda item: (item[0].created_at or datetime.min, item[0].id or 0), reverse=True)

        total_count = len(filtered)
        page = filtered[offset : offset + limit]
    page_spaces = {}
    if page:
        # Hydrate response relationships only for the requested page. Filtering
        # keeps the existing Python rules, including legacy JSON value shapes.
        detail_stmt = (
            select(Space).where(Space.id.in_([row.id for row, _ in page]))
            .options(
                selectinload(Space.space_characteristics).joinedload(SpaceCharacteristic.characteristic),
                selectinload(Space.space_temporal_patterns).joinedload(SpaceTemporalPattern.temporal_pattern),
                selectinload(Space.space_outcome_affordances).joinedload(SpaceOutcomeAffordance.outcome_affordance),
                selectinload(Space.space_governance_modes).joinedload(SpaceGovernanceMode.governance_mode),
                selectinload(Space.space_norms).joinedload(SpaceNorm.norm),
                selectinload(Space.space_images),
                selectinload(Space.space_rule_sets),
            )
        )
        with measure("space_hydrate"):
            page_spaces = {space.id: space for space in (await db.execute(detail_stmt)).scalars().unique().all()}
    with measure("space_serialize"):
        items = [_space_response_with_distance(page_spaces[row.id], distance) for row, distance in page]

    return SpaceListResponse(
        items=items,
        total_count=total_count,
        limit=limit,
        offset=offset,
        message=message_with_code(ResponseCodes.Space.NO_SEARCH_RESULTS) if total_count == 0 else None,
    )


def _space_event_schedule_label(event: Event) -> str | None:
    date_label = None
    if event.activity_date:
        try:
            date_label = datetime.strptime(event.activity_date, "%Y-%m-%d").strftime("%Y.%m.%d")
        except ValueError:
            date_label = event.activity_date

    if event.time_slots:
        slot_label = ", ".join(str(slot) for slot in event.time_slots if slot)
    else:
        start_time = event.start_time or ""
        end_time = event.end_time or ""
        slot_label = f"{start_time}~{end_time}".strip("~") or None

    if date_label and slot_label:
        return f"{date_label} {slot_label}"
    return date_label or slot_label


def _event_duration_hours(event: Event) -> float | None:
    if not event.start_time or not event.end_time:
        return None
    try:
        start = datetime.strptime(event.start_time, "%H:%M")
        end = datetime.strptime(event.end_time, "%H:%M")
    except ValueError:
        return None
    duration = (end - start).total_seconds() / 3600
    if duration < 0:
        duration += 24
    return round(duration, 2) if duration > 0 else None


async def _build_space_profile_summary(
    db: AsyncSession,
    *,
    space: Space,
    event_limit: int = 4,
) -> SpaceProfileSummaryResponse:
    space_assets = _space_assets_payload(space)
    thumbnail_url = space_assets[0].get("url") if space_assets else None

    public_event_lifecycle_statuses = ("PAYMENT_PENDING", "PAYMENT_COMPLETED", "EVENT_IN_PROGRESS", "EVENT_COMPLETED")
    event_where = (
        Event.space_id == space.id,
        Event.deleted_at.is_(None),
        Event.lifecycle_status.in_(public_event_lifecycle_statuses),
    )

    total_events = int((await db.execute(select(func.count(Event.id)).where(*event_where))).scalar() or 0)
    active_events = int(
        (
            await db.execute(
                select(func.count(Event.id)).where(
                    *event_where,
                    Event.lifecycle_status == "EVENT_IN_PROGRESS",
                )
            )
        ).scalar()
        or 0
    )

    event_rows_stmt = (
        select(Event)
        .where(*event_where)
        .order_by(Event.activity_date.desc(), Event.start_time.desc().nullslast(), Event.id.desc())
        .limit(event_limit)
    )
    recent_events = [
        SpaceFeedbackEventItem(
            event_id=event.id,
            title=event.title,
            activity_date=event.activity_date,
            activity_end_date=event.activity_end_date,
            start_time=event.start_time,
            end_time=event.end_time,
            schedule_label=_space_event_schedule_label(event),
            status=event.status,
            lifecycle_status=event.lifecycle_status,
            expected_participants=event.expected_participants,
            thumbnail_url=thumbnail_url,
        )
        for event in (await db.execute(event_rows_stmt)).scalars().all()
    ]

    review_where = (
        Event.space_id == space.id,
        Event.deleted_at.is_(None),
        EventReview.deleted_at.is_(None),
    )
    review_score_value = (
        await db.execute(
            select(func.avg(EventReview.overall_experience_rating))
            .join(Event, Event.id == EventReview.event_id)
            .where(*review_where)
        )
    ).scalar()
    review_score = round(float(review_score_value), 2) if review_score_value is not None else None

    fit_total, fit_positive = (
        await db.execute(
            select(
                func.count(EventReview.id),
                func.count(EventReview.id).filter(EventReview.space_suitability == "good_fit"),
            )
            .join(Event, Event.id == EventReview.event_id)
            .where(*review_where)
        )
    ).one()
    revisit_intent_rate = round((int(fit_positive or 0) / int(fit_total)) * 100, 1) if fit_total else None

    experience_rows = (
        await db.execute(
            select(EventReview.atmosphere_keywords, Event)
            .join(Event, Event.id == EventReview.event_id)
            .where(*review_where)
        )
    ).all()
    keyword_counter: Counter[str] = Counter()
    durations: list[float] = []
    for keywords, event in experience_rows:
        if isinstance(keywords, list):
            keyword_counter.update(str(keyword) for keyword in keywords if keyword)
        duration = _event_duration_hours(event)
        if duration is not None:
            durations.append(duration)
    review_tags = [keyword for keyword, _count in keyword_counter.most_common(6)]
    average_stay_hours = round(sum(durations) / len(durations), 1) if durations else None

    review_count = int(fit_total or 0)
    if review_count and review_score is not None:
        review_summary = f"후기 {review_count}개, 평균 {review_score}점"
    elif review_count:
        review_summary = f"후기 {review_count}개"
    else:
        review_summary = None
    apind_space_review_summary = (
        await db.execute(
            select(EventReviewSummaryCache.ai_summary)
            .where(
                EventReviewSummaryCache.space_id == int(space.id),
                EventReviewSummaryCache.review_type == REVIEW_TYPE_SPACE,
                EventReviewSummaryCache.status == "SUCCESS",
                EventReviewSummaryCache.ai_summary.is_not(None),
                EventReviewSummaryCache.deleted_at.is_(None),
            )
            .order_by(EventReviewSummaryCache.last_synced_at.desc().nullslast(), EventReviewSummaryCache.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if apind_space_review_summary and not suppress_personal_summary():
        review_summary = apind_space_review_summary

    return SpaceProfileSummaryResponse(
        space_id=space.id,
        space_code=space.space_id,
        total_events=total_events,
        active_events=active_events,
        recent_events=recent_events,
        review_score=review_score,
        revisit_intent_rate=revisit_intent_rate,
        average_stay_hours=average_stay_hours,
        review_tags=review_tags,
        review_summary=review_summary,
        **space_link_pair(space.id),
    )


def _cleanup_uploaded_space_items(uploaded_items: list[dict[str, Any]]) -> None:
    if not uploaded_items:
        return
    s3 = S3FileUtil()
    for item in uploaded_items:
        try:
            s3.delete_file(item["key"])
        except Exception:
            logger.warning("공간 이미지 업로드 롤백 실패: key=%s", item["key"])


def _validate_required_merged(request: SpaceCreateRequest, existing: Space) -> list[str]:
    """PATCH 최종 저장 시: request + 기존 space 병합 후 필수 필드 검증."""
    key_to_attr = {
        "name": "name",
        "owner_type": "owner_type",
        "space_type": "space_type",
        "space_type_description": "space_type_description",
        "address": "address",
        "address_detail": "address_detail",
    }
    missing = []
    for key in SPACE_REQUIRED_FIELDS:
        val = getattr(request, key, None)
        if val is None or (isinstance(val, str) and not val.strip()):
            val = getattr(existing, key_to_attr[key], None)
        if val is None or (isinstance(val, str) and not str(val).strip()):
            missing.append(key)
    return missing


def _validate_space_required_for_activation(space: Space) -> list[str]:
    key_to_attr = {
        "name": "name",
        "owner_type": "owner_type",
        "space_type": "space_type",
        "space_type_description": "space_type_description",
        "address": "address",
        "address_detail": "address_detail",
    }
    missing = []
    for key in SPACE_REQUIRED_FIELDS:
        val = getattr(space, key_to_attr[key], None)
        if val is None or (isinstance(val, str) and not str(val).strip()):
            missing.append(key)
    return missing


def _request_to_space_infos(request: SpaceCreateRequest, existing_infos: dict | None = None) -> dict | None:
    """260424 SPACE-P-01 기준 공간 등록에는 별도 raw 보조 JSON을 받지 않는다."""
    return dict(existing_infos or {}) or None


def _merge_rule_payload(
    request: SpaceRuleSetCreateRequest,
    existing_admin_rules: dict | None = None,
) -> dict | None:
    """규칙 화면(아웃컴 키워드 포함)에서 온 구조화 필드를 admin_rules에 병합."""
    merged = dict(existing_admin_rules or {})
    if request.admin_rules is not None:
        admin_rules = (
            request.admin_rules.model_dump(exclude_none=True)
            if hasattr(request.admin_rules, "model_dump")
            else request.admin_rules
        )
        merged.update(admin_rules)
        # Older apps submit labels only. Do not let a previously migrated code
        # override the owner's newly selected ban/allow label.
        for kind in ("food", "alcohol"):
            if f"{kind}_policy" in admin_rules and f"{kind}_policy_code" not in admin_rules:
                merged.pop(f"{kind}_policy_code", None)
                merged.pop(f"{kind}PolicyCode", None)
                code = operating_history.policy_code(admin_rules, kind)
                if code:
                    merged[f"{kind}_policy_code"] = code
    if request.outcome_keywords is not None:
        merged["outcome_keywords"] = request.outcome_keywords
        merged["activity_tags"] = request.outcome_keywords
    _normalize_operation_period_payload(merged)
    operating_history.normalize_current_food(merged)
    merged = normalize_rule_display_values(merged)
    return merged or None


def _parse_rule_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}", text)
    if match:
        text = match.group(0)
    for fmt in ("%Y-%m-%d", "%Y.%m.%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _first_rule_value(payload: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = payload.get(key)
        if value is not None and not (isinstance(value, str) and not value.strip()):
            return value
    return None


def _parse_rule_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    match = re.search(r"-?\d+", str(value))
    if not match:
        return None
    try:
        return int(match.group(0))
    except ValueError:
        return None


def _normalize_operation_period_type(value: Any) -> str | None:
    text = str(value or "").strip()
    upper = text.upper()
    if upper in {"ALWAYS", "ALL", "상시"} or "상시" in text:
        return "ALWAYS"
    if upper in {"SPECIFIC", "CUSTOM", "DATE_RANGE", "특정기간", "특정 기간"} or "특정" in text:
        return "SPECIFIC"
    return upper or None


def _normalize_operation_period_payload(admin_rules: dict[str, Any]) -> None:
    """운영 기간 값을 표준 키로 보강한다.

    기존 FE 호환을 위해 operation_period 문자열은 유지하되, 정책 계산/화면 표시용
    operation_period_type, operation_start_date, operation_end_date를 함께 저장한다.
    """
    if not isinstance(admin_rules, dict):
        return

    raw_period = admin_rules.get("operation_period")
    if isinstance(raw_period, dict):
        for src_key, dst_key in (
            ("type", "operation_period_type"),
            ("period_type", "operation_period_type"),
            ("start", "operation_start_date"),
            ("start_date", "operation_start_date"),
            ("end", "operation_end_date"),
            ("end_date", "operation_end_date"),
            ("label", "operation_period"),
        ):
            if raw_period.get(src_key) is not None and admin_rules.get(dst_key) is None:
                admin_rules[dst_key] = raw_period[src_key]

    period_text = str(raw_period or "").strip() if raw_period is not None else ""
    explicit_period_type = _normalize_operation_period_type(
        _first_rule_value(admin_rules, "operation_period_type", "operationPeriodType", "period_type", "type", "operation_period")
    )
    if explicit_period_type == "ALWAYS":
        admin_rules["operation_period_type"] = "ALWAYS"
        admin_rules["operation_period"] = "상시"
        for key in (
            "operation_start_date",
            "operationPeriodStartDate",
            "operation_period_start_date",
            "operation_period_start",
            "period_start",
            "start_date",
            "startDate",
            "operation_end_date",
            "operationPeriodEndDate",
            "operation_period_end_date",
            "operation_period_end",
            "period_end",
            "end_date",
            "endDate",
        ):
            admin_rules.pop(key, None)
        return

    if period_text:
        matches = re.findall(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}", period_text)
        if len(matches) >= 2:
            admin_rules.setdefault("operation_start_date", matches[0])
            admin_rules.setdefault("operation_end_date", matches[1])

    start_date = _parse_rule_date(
        _first_rule_value(
            admin_rules,
            "operation_start_date",
            "operationPeriodStartDate",
            "operation_period_start_date",
            "operation_period_start",
            "period_start",
            "start_date",
            "startDate",
        )
    )
    end_date = _parse_rule_date(
        _first_rule_value(
            admin_rules,
            "operation_end_date",
            "operationPeriodEndDate",
            "operation_period_end_date",
            "operation_period_end",
            "period_end",
            "end_date",
            "endDate",
        )
    )
    period_type = explicit_period_type
    if start_date and end_date:
        period_type = "SPECIFIC"
    elif period_type is None:
        period_type = "ALWAYS" if period_text == "상시" else None

    if period_type:
        admin_rules["operation_period_type"] = period_type
    if start_date:
        admin_rules["operation_start_date"] = start_date.isoformat()
    if end_date:
        admin_rules["operation_end_date"] = end_date.isoformat()
    if period_type == "ALWAYS":
        admin_rules["operation_period"] = "상시"
    elif period_type == "SPECIFIC" and start_date and end_date:
        admin_rules["operation_period"] = f"{start_date.isoformat()} ~ {end_date.isoformat()}"


def _apply_operation_period_to_space(space: Space, admin_rules: dict[str, Any] | None) -> None:
    if not isinstance(admin_rules, dict):
        return
    _normalize_operation_period_payload(admin_rules)
    period_type = _normalize_operation_period_type(admin_rules.get("operation_period_type"))
    start_date = _parse_rule_date(admin_rules.get("operation_start_date"))
    end_date = _parse_rule_date(admin_rules.get("operation_end_date"))
    if period_type:
        space.operation_period_type = period_type
    if period_type == "ALWAYS":
        space.operation_start_date = None
        space.operation_end_date = None
    elif period_type == "SPECIFIC":
        space.operation_start_date = start_date
        space.operation_end_date = end_date
    else:
        if start_date:
            space.operation_start_date = start_date
        if end_date:
            space.operation_end_date = end_date


_WEEKDAY_OPERATION_HOUR_KEYS = {
    "월": 0,
    "월요일": 0,
    "monday": 0,
    "mon": 0,
    "화": 1,
    "화요일": 1,
    "tuesday": 1,
    "tue": 1,
    "수": 2,
    "수요일": 2,
    "wednesday": 2,
    "wed": 2,
    "목": 3,
    "목요일": 3,
    "thursday": 3,
    "thu": 3,
    "금": 4,
    "금요일": 4,
    "friday": 4,
    "fri": 4,
    "토": 5,
    "토요일": 5,
    "saturday": 5,
    "sat": 5,
    "일": 6,
    "일요일": 6,
    "sunday": 6,
    "sun": 6,
}
_WEEKDAY_OPERATION_HOUR_NAMES = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_CLOSED_OPERATION_HOUR_VALUES = {"", "-", "closed", "휴무", "없음", "미운영", "off"}


def _operation_hour_range(value: Any) -> tuple[str, str] | None:
    """Return a canonical time range, or ``None`` for an explicit closed day."""
    text = str(value or "").strip()
    normalized = text.replace("–", "-").replace("—", "-").replace("~", "-").replace(" ", "")
    if normalized.lower() in _CLOSED_OPERATION_HOUR_VALUES:
        return None
    parts = normalized.split("-")
    if len(parts) != 2:
        raise ValueError("operation_hours must use HH:MM-HH:MM or a closed-day value")
    try:
        start = time.fromisoformat(parts[0]).strftime("%H:%M")
        end = time.fromisoformat(parts[1]).strftime("%H:%M")
    except ValueError as exc:
        raise ValueError("operation_hours must use HH:MM-HH:MM") from exc
    return start, end


def _weekly_schedule_from_operation_hours(
    space: Space,
    admin_rules: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, str]] | None:
    """Translate the registration screen's operation_hours value into booking data.

    The legacy rule screen stores a single string, while the weekly registration UI
    sends a Korean weekday map. Keeping the original value in ``admin_rules`` avoids
    a response contract change; this projection makes it authoritative for booking.
    """
    if not isinstance(admin_rules, dict) or "operation_hours" not in admin_rules:
        return None
    raw_hours = admin_rules.get("operation_hours")
    day_values: dict[int, Any] = {}
    if isinstance(raw_hours, dict):
        hours_by_key = {str(key).strip().lower(): value for key, value in raw_hours.items()}
        for group, weekdays in (("weekday", range(5)), ("weekend", range(5, 7))):
            if group in hours_by_key:
                day_values.update(dict.fromkeys(weekdays, hours_by_key[group]))
        # An explicit weekday takes precedence over a legacy group default.
        for key, value in hours_by_key.items():
            weekday = _WEEKDAY_OPERATION_HOUR_KEYS.get(key)
            if weekday is not None:
                day_values[weekday] = value
        if not day_values:
            raise ValueError("operation_hours weekday map must include at least one valid weekday")
    elif isinstance(raw_hours, str):
        # Existing clients using a single time range keep the historical all-days meaning.
        day_values = {weekday: raw_hours for weekday in range(7)}
    elif raw_hours is not None:
        raise ValueError("operation_hours must be a string or weekday map")
    else:
        return None

    schedule_days: list[dict[str, Any]] = []
    opening_hours: dict[str, str] = {}
    for weekday, weekday_name in enumerate(_WEEKDAY_OPERATION_HOUR_NAMES):
        parsed_range = _operation_hour_range(day_values.get(weekday, "휴무"))
        if parsed_range is None:
            schedule_days.append({"weekday": weekday, "enabled": False, "start_time": None, "end_time": None})
            opening_hours[weekday_name] = "closed"
            continue
        start_time, end_time = parsed_range
        schedule_days.append({"weekday": weekday, "enabled": True, "start_time": start_time, "end_time": end_time})
        opening_hours[weekday_name] = f"{start_time}-{end_time}"

    if isinstance(raw_hours, dict):
        holiday_value = next((raw_hours[key] for key in ("공휴일", "holidays", "holiday") if key in raw_hours), None)
    else:
        holiday_value = None
    if holiday_value is None and isinstance(space.opening_hours, dict):
        holiday_value = space.opening_hours.get("holidays")
    if holiday_value is not None:
        opening_hours["holidays"] = str(holiday_value)

    period_type = str(space.operation_period_type or "ALWAYS").upper()
    schedule = validate_weekly_schedule(
        {
            "period_type": period_type if period_type in {"ALWAYS", "SPECIFIC"} else "ALWAYS",
            "start_date": space.operation_start_date.isoformat() if space.operation_start_date else None,
            "end_date": space.operation_end_date.isoformat() if space.operation_end_date else None,
            "days": schedule_days,
        }
    )
    return schedule, opening_hours


def _apply_operation_hours_to_space(space: Space, admin_rules: dict[str, Any] | None) -> None:
    projection = _weekly_schedule_from_operation_hours(space, admin_rules)
    if projection is None:
        return
    weekly_schedule, opening_hours = projection
    space.weekly_operating_schedule = weekly_schedule
    # Retain the legacy representation for existing read APIs and APIND policy checks.
    space.opening_hours = opening_hours


def _apply_capacity_rules_to_space(space: Space, admin_rules: dict[str, Any] | None) -> None:
    if not isinstance(admin_rules, dict):
        return
    capacity = admin_rules.get("capacity") if isinstance(admin_rules.get("capacity"), dict) else {}
    max_capacity = _parse_rule_int(
        _first_rule_value(admin_rules, "max_capacity", "maximum_capacity", "maxCapacity")
        or _first_rule_value(capacity, "max", "maximum", "max_capacity", "maximum_capacity")
    )
    min_capacity = _parse_rule_int(
        _first_rule_value(admin_rules, "min_capacity", "minimum_capacity", "minCapacity")
        or _first_rule_value(capacity, "min", "minimum", "min_capacity", "minimum_capacity")
    )
    if max_capacity is not None:
        space.max_capacity = max_capacity
    if min_capacity is not None:
        space.min_capacity = min_capacity


def _apply_entry_notice_to_space(space: Space, admin_rules: dict[str, Any] | None) -> None:
    if not isinstance(admin_rules, dict):
        return
    entry_notice = _first_rule_value(admin_rules, "entry_notice", "entryNotice", "separate_entry_notice", "separateEntryNotice")
    if entry_notice is not None:
        space.entry_notice = str(entry_notice).strip() or None


def _normalized_admin_rules(admin_rules: dict | None) -> dict | None:
    if not isinstance(admin_rules, dict):
        return None
    normalized = normalize_rule_display_values(admin_rules)
    normalized.pop("outcome_keywords", None)
    return normalized or None


def _rule_outcome_keywords(admin_rules: dict | None) -> list[str] | None:
    if not isinstance(admin_rules, dict):
        return None
    raw_keywords = admin_rules.get("outcome_keywords")
    if raw_keywords is None:
        raw_keywords = admin_rules.get("activity_tags")
    if raw_keywords is None:
        return None
    if isinstance(raw_keywords, list):
        keywords = [str(item).strip() for item in raw_keywords if str(item).strip()]
        return keywords or None
    text = str(raw_keywords).strip()
    return [text] if text else None


def _rule_set_snapshot(rule_set: SpaceRuleSet) -> dict[str, Any]:
    admin_rules = rule_set.admin_rules if isinstance(rule_set.admin_rules, dict) else None
    return {
        "status": rule_set.status,
        "registration_stage": rule_set.registration_stage,
        "is_active": rule_set.is_active,
        "outcome_description": rule_set.outcome_description,
        "outcome_keywords": _rule_outcome_keywords(admin_rules),
        "admin_rules": _normalized_admin_rules(admin_rules),
    }


def _rule_set_history_diff(before_snapshot: dict[str, Any], after_snapshot: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    before_changed: dict[str, Any] = {}
    after_changed: dict[str, Any] = {}
    for key in before_snapshot.keys() | after_snapshot.keys():
        before_value = before_snapshot.get(key)
        after_value = after_snapshot.get(key)
        if before_value != after_value:
            before_changed[key] = before_value
            after_changed[key] = after_value
    return before_changed, after_changed


RULE_CHANGE_TYPE_INITIAL = "INITIAL"
RULE_CHANGE_TYPE_LIGHT_DELIBERATION = "LIGHT_DELIBERATION"
RULE_CHANGE_TYPE_SYSTEM_REVIEW = "SYSTEM_REVIEW"
RULE_CHANGE_TYPE_OWNER_EDIT = "OWNER_EDIT"
RULE_CHANGE_TYPES = {
    RULE_CHANGE_TYPE_INITIAL,
    RULE_CHANGE_TYPE_LIGHT_DELIBERATION,
    RULE_CHANGE_TYPE_SYSTEM_REVIEW,
    RULE_CHANGE_TYPE_OWNER_EDIT,
}


def _rule_revision_version(major_version: int, minor_version: int) -> str:
    return f"v{major_version}.{minor_version}"


def _rule_revision_payload(history: SpaceRuleSetHistory | None) -> dict[str, Any]:
    if history is None or history.major_version is None or history.minor_version is None:
        return {
            "revision_id": None,
            "major_version": 1,
            "minor_version": 0,
            "version": "v1.0",
            "change_type": RULE_CHANGE_TYPE_INITIAL,
            "parent_revision_id": None,
        }
    return {
        "revision_id": history.id,
        "major_version": int(history.major_version),
        "minor_version": int(history.minor_version),
        "version": _rule_revision_version(int(history.major_version), int(history.minor_version)),
        "change_type": history.change_type or RULE_CHANGE_TYPE_INITIAL,
        "parent_revision_id": history.parent_revision_id,
    }


def _proposed_rule_revision(current: dict[str, Any], change_type: str) -> dict[str, Any]:
    next_revision = _next_rule_revision(current, change_type)
    return {
        "revision_id": None,
        **next_revision,
        "version": _rule_revision_version(next_revision["major_version"], next_revision["minor_version"]),
        "change_type": change_type,
        "parent_revision_id": current.get("revision_id"),
    }


async def _current_rule_revision(session: AsyncSession, rule_set: SpaceRuleSet) -> dict[str, Any]:
    return _rule_revision_payload(await _latest_rule_revision(session, rule_set.id))


def _next_rule_revision(current: dict[str, Any], change_type: str) -> dict[str, int]:
    major_version = int(current["major_version"])
    minor_version = int(current["minor_version"])
    if change_type == RULE_CHANGE_TYPE_LIGHT_DELIBERATION:
        return {"major_version": major_version, "minor_version": minor_version + 1}
    if change_type in {RULE_CHANGE_TYPE_SYSTEM_REVIEW, RULE_CHANGE_TYPE_OWNER_EDIT}:
        return {"major_version": major_version + 1, "minor_version": 0}
    raise ValueError(f"Unsupported rule revision change type: {change_type}")


def _rule_revision_display_label(version: str, *, proposal: bool, locale: str | None = None) -> str:
    if normalize_locale(locale) == "en":
        return f"Proposal {version}" if proposal else f"Current {version}"
    return f"제안 {version}" if proposal else f"현재 {version}"


def _rule_content_changed(before_snapshot: dict[str, Any], after_snapshot: dict[str, Any]) -> bool:
    """등록 단계 이동만으로 공간 규칙 버전을 만들지 않는다."""
    return any(
        before_snapshot.get(key) != after_snapshot.get(key)
        for key in ("admin_rules", "outcome_description", "outcome_keywords")
    )


async def _latest_rule_revision(
    session: AsyncSession,
    rule_set_id: int,
) -> SpaceRuleSetHistory | None:
    stmt = (
        select(SpaceRuleSetHistory)
        .where(
            SpaceRuleSetHistory.space_rule_set_id == rule_set_id,
            SpaceRuleSetHistory.deleted_at.is_(None),
            SpaceRuleSetHistory.change_type.in_(RULE_CHANGE_TYPES),
        )
        .order_by(
            SpaceRuleSetHistory.major_version.desc(),
            SpaceRuleSetHistory.minor_version.desc(),
            SpaceRuleSetHistory.id.desc(),
        )
        .limit(1)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def _lock_rule_set_revision(session: AsyncSession, rule_set_id: int) -> None:
    """동일 규칙의 동시 승인/수정에서 동일 버전이 생기지 않도록 행을 잠근다."""
    # Match owner edits and operating-history writers: space, then its rule.
    # Do not autoflush a pending rule update before acquiring the parent lock.
    with session.no_autoflush:
        space_id = select(SpaceRuleSet.space_id).where(SpaceRuleSet.id == rule_set_id).scalar_subquery()
        await session.execute(select(Space.id).where(Space.id == space_id).with_for_update())
        await session.execute(select(SpaceRuleSet.id).where(SpaceRuleSet.id == rule_set_id).with_for_update())


async def _ensure_initial_rule_revision(
    session: AsyncSession,
    *,
    rule_set: SpaceRuleSet,
    snapshot: dict[str, Any],
    created_by_user_id: int | None,
) -> SpaceRuleSetHistory:
    await _lock_rule_set_revision(session, rule_set.id)
    current = await _latest_rule_revision(session, rule_set.id)
    if current is not None:
        return current

    initial = SpaceRuleSetHistory(
        space_rule_set_id=rule_set.id,
        before=None,
        after=deepcopy(snapshot),
        major_version=1,
        minor_version=0,
        parent_revision_id=None,
        change_type=RULE_CHANGE_TYPE_INITIAL,
        created_by_user_id=created_by_user_id,
    )
    session.add(initial)
    await session.flush()
    return initial


async def _record_versioned_rule_change(
    session: AsyncSession,
    *,
    rule_set: SpaceRuleSet,
    change_type: str,
    before_snapshot: dict[str, Any],
    after_snapshot: dict[str, Any],
    created_by_user_id: int | None,
) -> SpaceRuleSetHistory:
    if change_type not in {RULE_CHANGE_TYPE_LIGHT_DELIBERATION, RULE_CHANGE_TYPE_SYSTEM_REVIEW, RULE_CHANGE_TYPE_OWNER_EDIT}:
        raise ValueError(f"Unsupported versioned rule change type: {change_type}")

    await _lock_rule_set_revision(session, rule_set.id)
    parent = await _latest_rule_revision(session, rule_set.id)
    if parent is None:
        parent = await _ensure_initial_rule_revision(
            session,
            rule_set=rule_set,
            snapshot=before_snapshot,
            created_by_user_id=created_by_user_id,
        )

    next_revision = _next_rule_revision(_rule_revision_payload(parent), change_type)
    history = SpaceRuleSetHistory(
        space_rule_set_id=rule_set.id,
        before=deepcopy(before_snapshot),
        after=deepcopy(after_snapshot),
        major_version=next_revision["major_version"],
        minor_version=next_revision["minor_version"],
        parent_revision_id=parent.id,
        change_type=change_type,
        created_by_user_id=created_by_user_id,
    )
    session.add(history)
    await session.flush()
    return history


def _request_to_space_kwargs(request: SpaceCreateRequest, owner_id: str, *, status: str) -> dict:
    """Space 생성/업데이트용 kwargs. DB 필수 컬럼은 플레이스홀더 허용(draft)."""
    name = (request.name or "").strip() or "임시 공간"
    address = (request.address or "").strip() or "(입력 대기)"
    space_type = (request.space_type or "").strip() or "실내"
    owner_type = request.owner_type or "불명확"
    fee_type = "무료"
    now = datetime.utcnow()
    coordinate = _normalize_coordinate(request.coordinate) or {}
    return {
        "name": name,
        "space_type": space_type,
        "space_type_description": request.space_type_description,
        "owner_type": owner_type,
        "address": address,
        "zip_code": request.zip_code,
        "address_detail": request.address_detail,
        "coordinate": coordinate,
        "owner_id": owner_id,
        "entry_notice": request.entry_notice,
        "fee_policy": fee_type,
        "fee_amount_unit": "KRW",
        "accessibility": [],
        "amenities": [],
        "memory_narrative": request.memory_narrative,
        "space_infos": _request_to_space_infos(request),
        "status": status,
        "rating": 0.0,
        "sensors": {},
        "created_at": now,
        "updated_at": now,
    }


def _apply_request_to_space(space: Space, request: SpaceCreateRequest) -> None:
    """request에서 None이 아닌 필드만 space에 반영 (PATCH용)."""
    if request.name is not None:
        space.name = request.name.strip() or space.name
    if request.space_type is not None:
        space.space_type = request.space_type.strip() or space.space_type
    if request.owner_type is not None:
        space.owner_type = request.owner_type
    if request.address is not None:
        space.address = request.address.strip() or space.address
    if request.space_type_description is not None:
        space.space_type_description = request.space_type_description
    if request.zip_code is not None:
        space.zip_code = request.zip_code
    if request.address_detail is not None:
        space.address_detail = request.address_detail
    if request.coordinate is not None:
        space.coordinate = _normalize_coordinate(request.coordinate) or request.coordinate
    if request.memory_narrative is not None:
        space.memory_narrative = request.memory_narrative
    if request.entry_notice is not None:
        space.entry_notice = request.entry_notice.strip() or None
    new_infos = _request_to_space_infos(request, space.space_infos or {})
    if new_infos is not None:
        space.space_infos = new_infos


def generate_space_id(name: str) -> str:
    """공간 ID 생성 (SPACE-{NAME}-{UUID})"""
    # 이름을 대문자로 변환하고 공백을 제거
    name_part = name.upper().replace(" ", "")[:20]
    # 짧은 UUID 생성
    uuid_part = str(uuid.uuid4())[:8].upper()
    return f"SPACE-{name_part}-{uuid_part}"


def _auto_peer_group_name(space: Space) -> str:
    name = (space.name or "").strip() or "공간"
    return f"{name} 피어그룹"


async def _ensure_space_owner_peer_group(session: AsyncSession, space: Space, owner_user_id: int) -> PeerGroup:
    group_stmt = select(PeerGroup).where(
        PeerGroup.space_id == space.id,
        PeerGroup.created_by_user_id == owner_user_id,
        PeerGroup.deleted_at.is_(None),
        PeerGroup.status == "ACTIVE",
    )
    group_result = await session.execute(group_stmt)
    group = group_result.scalar_one_or_none()
    if group is None:
        group = PeerGroup(
            space_id=space.id,
            created_by_user_id=owner_user_id,
            group_name=_auto_peer_group_name(space),
            group_type="SPACE_STEWARD",
            description=f"{space.name} 공간 운영/숙의 검토를 위한 기본 피어그룹입니다.",
            tags=[space.space_type] if space.space_type else [],
            address=space.address,
            member_ids={"user_ids": [owner_user_id]},
            max_members=10,
            current_member_count=1,
            can_approve_bookings=True,
            can_modify_rules=True,
            can_access_analytics=False,
            status="ACTIVE",
            notification_preferences={"auto_created": True, "source": "space_create"},
        )
        session.add(group)
        await session.flush()

    member_stmt = select(PeerGroupMember).where(
        PeerGroupMember.peer_group_id == group.id,
        PeerGroupMember.user_id == owner_user_id,
    )
    member_result = await session.execute(member_stmt)
    member = member_result.scalar_one_or_none()
    if member is None:
        session.add(PeerGroupMember(peer_group_id=group.id, user_id=owner_user_id, role="ADMIN", status="ACTIVE"))
    else:
        member.role = "ADMIN"
        member.status = "ACTIVE"
        member.deleted_at = None

    snapshot_user_ids: list[int] = []
    if isinstance(group.member_ids, dict):
        raw_user_ids = group.member_ids.get("user_ids")
        if isinstance(raw_user_ids, list):
            for raw_user_id in raw_user_ids:
                try:
                    snapshot_user_ids.append(int(raw_user_id))
                except (TypeError, ValueError):
                    continue
    if owner_user_id not in snapshot_user_ids:
        snapshot_user_ids.append(owner_user_id)
    group.member_ids = {"user_ids": sorted(set(snapshot_user_ids))}

    active_count_stmt = select(func.count()).select_from(PeerGroupMember).where(
        PeerGroupMember.peer_group_id == group.id,
        PeerGroupMember.deleted_at.is_(None),
        PeerGroupMember.status == "ACTIVE",
    )
    active_count_result = await session.execute(active_count_stmt)
    group.current_member_count = max(int(active_count_result.scalar() or 0), len(group.member_ids["user_ids"]))
    return group


@router.post(
    "",
    response_model=SpaceCreateResponse,
    openapi_extra={
        "summary": "공간 등록 시작/저장",
        "x-modified-at": "2026-02-19",
        "x-changelog": "공간 필드명 통일. status는 draft/completed만 사용하며, 실제 spaces.status는 규칙 최종 활성화 전까지 draft로 유지.",
        "x-summary-kr": "공간 등록",
        "description": (
            "[공간등록] 기본 정보 저장 API. "
            "multipart/form-data(data + image_files[])를 권장하며, 이미지 없이 JSON 본문도 허용합니다.\n\n"
            f"{SPACE_CREATE_FIELD_TABLE_DESCRIPTION}"
        ),
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "examples": {
                        "space_register_with_images": {
                            "summary": "공간등록 + 이미지 업로드(권장)",
                            "value": {
                                "data": "{\"status\":\"draft\",\"name\":\"배다리 공유주방\",\"owner_type\":\"공공\",\"space_type\":\"실내\",\"space_type_description\":\"지역 커뮤니티 활동을 위한 다목적 실내 공간\",\"address\":\"인천 동구 배다리로 10\",\"zip_code\":\"22512\",\"address_detail\":\"3층\",\"coordinate\":{\"lat\":37.4769,\"lng\":126.6368},\"memory_narrative\":\"주민이 함께 운영하는 공유 공간입니다.\",\"entry_notice\":\"출입 비밀번호는 예약 확정 후 알림으로 안내됩니다.\"}",
                                "image_files": "(binary files)"
                            },
                        }
                    }
                },
                "application/json": {
                    "examples": {
                        "space_register_without_images": {
                            "summary": "이미지 없이 임시저장(JSON)",
                            "value": {
                                "status": "draft",
                                "name": "배다리 공유주방",
                                "owner_type": "공공",
                                "space_type": "실내",
                                "space_type_description": "지역 커뮤니티 활동을 위한 다목적 실내 공간",
                                "address": "인천 동구 배다리로 10",
                                "coordinate": {"lat": 37.4769, "lng": 126.6368},
                                "entry_notice": "출입 비밀번호는 예약 확정 후 알림으로 안내됩니다."
                            },
                        }
                    }
                },
            },
        },
    },
)
@router.post(
    "/",
    response_model=SpaceCreateResponse,
    include_in_schema=False,
)
async def create_space(
    http_request: Request,
    background_tasks: BackgroundTasks,
    data: str | None = Form(None, description="SpaceCreateRequest JSON 문자열"),
    image_files: list[UploadFile] | None = File(
        None,
        description="공간 사진 파일 목록. multipart/form-data로 data(JSON)와 함께 전송합니다.",
    ),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """
    공간 등록의 첫 저장 요청입니다.
    기본은 multipart/form-data (`data` + `image_files`)이며,
    이미지 없이 저장할 때는 application/json 본문도 허용합니다.
    multipart/form-data로 `data`(SpaceCreateRequest JSON 문자열)와 `image_files`를 함께 받아,
    공간 기본 정보와 공간 사진을 한 번에 저장합니다.
    처음 호출하면 공간 레코드를 만들고 `id`를 반환합니다. 이후 화면 저장은 `PATCH /api/spaces/{id}`로 이어집니다.
    `request.status=draft`는 임시저장이고, `request.status=completed`는 공간 정보 입력 완료 의미입니다.
    단, 실제 `spaces.status`는 규칙이 최종 활성화되기 전까지 `draft`로 유지됩니다.
    공간 정보 입력 완료(`completed`) 시 DID 소유증명(vcType=2, legacy scType=4 포함)을 비동기로 요청합니다. 실제 검증은 공간 관리자 자격 행사 시점의 DID VP 검증 API에서 수행합니다.
    """
    uploaded_items: list[dict[str, Any]] = []
    persisted = False
    try:
        request = await _parse_space_request_from_http(http_request, data)
        await _fill_coordinate_from_address_if_needed(request)
        filtered_image_files = _filter_space_image_files(image_files)
        is_complete = request.status == "completed"
        if is_complete:
            missing = _validate_required_for_final(request)
            if not filtered_image_files:
                missing.append("image_files")
            if missing:
                rc = ResponseCodes.Space.REQUIRED_FIELDS_MISSING
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": rc.code,
                        "content": _format_missing_fields_content(missing),
                        "missing_fields": missing,
                    },
                )

        uploaded_items = await _upload_space_image_files(filtered_image_files, user_data["user_id"]) if filtered_image_files else []
        async for session in get_async_db():
            owner_id = f"u_{user_data['user_id']}"
            kwargs = _request_to_space_kwargs(request, owner_id, status="draft")
            name_for_id = (request.name or "").strip() or "TEMP"
            space_id = generate_space_id(name_for_id)

            stmt = select(Space).where(Space.space_id == space_id)
            result = await session.execute(stmt)
            if result.scalar_one_or_none():
                space_id = generate_space_id(name_for_id + str(uuid.uuid4())[:4])

            new_space = Space(space_id=space_id, **kwargs)
            new_space.space_rule_sets = []
            if is_complete:
                await provider_management.assert_paid_space_setup(session, int(user_data["user_id"]), new_space)
            session.add(new_space)
            await session.flush()
            await _ensure_space_owner_peer_group(session, new_space, int(user_data["user_id"]))
            if uploaded_items:
                await _replace_space_images(session, new_space, uploaded_items)
            await session.commit()
            persisted = True
            await session.refresh(new_space)
            await session.refresh(new_space, attribute_names=["space_images"])

            logger.info(f"Space {'created' if is_complete else 'draft'} created: {space_id} by user {user_data['user_id']}")

            duplicate_completed_address = False
            if is_complete:
                duplicate_completed_address = await _has_duplicate_completed_address(
                    session,
                    address=new_space.address,
                    address_detail=new_space.address_detail,
                    exclude_space_id=new_space.id,
                )

            if is_complete and duplicate_completed_address:
                logger.warning(
                    "Space completion pending review due to duplicate completed address: space_id=%s, address=%s",
                    new_space.id,
                    new_space.address,
                )
                response_message = message_with_code(
                    ResponseCodes.Space.DUPLICATE_ADDRESS_PENDING_REVIEW,
                    duplicate_address=True,
                    admin_review_required=True,
                    assets=_space_assets_payload(new_space),
                    components={},
                )
                return SpaceCreateResponse(success=True, message=response_message, id=new_space.id)

            if is_complete:
                background_tasks.add_task(issue_space_ownership_proof, new_space.id)
                sync_result = await sync_space_to_apind(new_space.id, trigger="space_create_completed")
                logger.info("APind sync result after create-completed: space_id=%s result=%s", new_space.id, sync_result)

            if is_complete:
                response_message = message_with_code(ResponseCodes.Space.REGISTER_SUCCESS, assets=_space_assets_payload(new_space), components={})
            else:
                response_message = message_with_code(ResponseCodes.Space.DRAFT_SAVED, assets=_space_assets_payload(new_space), components={})

            return SpaceCreateResponse(success=True, message=response_message, id=new_space.id)

    except HTTPException:
        if not persisted:
            _cleanup_uploaded_space_items(uploaded_items)
        raise
    except (IntegrityError, DataError, StatementError) as e:
        if not persisted:
            _cleanup_uploaded_space_items(uploaded_items)
        logger.error(f"공간 등록 DB 오류: {e}")
        logger.error(f"Traceback: {traceback.format_exc()}")
        rc = ResponseCodes.Space.REGISTER_FAILED
        raise HTTPException(
            status_code=500,
            detail={"code": rc.code, "content": _extract_space_register_failure_content(e, rc.content)},
        )
    except Exception as e:
        if not persisted:
            _cleanup_uploaded_space_items(uploaded_items)
        logger.error(f"공간 등록 중 오류: {e}")
        logger.error(f"Traceback: {traceback.format_exc()}")
        rc = ResponseCodes.Space.REGISTER_FAILED
        raise HTTPException(
            status_code=500,
            detail={"code": rc.code, "content": _extract_space_register_failure_content(e, rc.content)},
        )


@router.patch(
    "/{id}",
    response_model=SpaceCreateResponse,
    openapi_extra={
        "summary": "공간 등록 이어서 저장",
        "x-summary-kr": "공간 임시저장/최종저장",
        "description": (
            "[공간등록] 이어서 저장 API. "
            "처음 생성 시 반환된 space id로 호출합니다. "
            "draft 공간의 등록 저장은 소유증명 VP 검증 전에 허용하고, 기존 completed 공간의 운영 정보 수정은 소유증명 VP 검증을 요구합니다.\n\n"
            f"{SPACE_CREATE_FIELD_TABLE_DESCRIPTION}"
        ),
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "examples": {
                        "space_update_with_images": {
                            "summary": "공간 정보 수정 + 이미지 교체",
                            "value": {
                                "data": "{\"status\":\"completed\",\"name\":\"배다리 공유주방(수정)\",\"owner_type\":\"공공\",\"space_type\":\"실내\",\"space_type_description\":\"지역 커뮤니티 활동을 위한 다목적 실내 공간\",\"address\":\"인천 동구 배다리로 10\",\"address_detail\":\"3층\",\"coordinate\":{\"lat\":37.4769,\"lng\":126.6368},\"entry_notice\":\"출입 비밀번호는 예약 확정 후 알림으로 안내됩니다.\"}",
                                "image_files": "(binary files)"
                            },
                        }
                    }
                },
                "application/json": {
                    "examples": {
                        "space_update_json": {
                            "summary": "이미지 없이 필드만 이어서 저장(JSON)",
                            "value": {
                                "status": "draft",
                                "space_type_description": "지역 커뮤니티 활동을 위한 다목적 실내 공간",
                                "coordinate": {"lat": 37.4769, "lng": 126.6368},
                                "entry_notice": "출입 비밀번호는 예약 확정 후 알림으로 안내됩니다."
                            },
                        }
                    }
                },
            },
        },
    },
)
@router.patch(
    "/{id}/",
    response_model=SpaceCreateResponse,
    include_in_schema=False,
)
async def update_space(
    http_request: Request,
    id: int,
    background_tasks: BackgroundTasks,
    data: str | None = Form(None, description="SpaceCreateRequest JSON 문자열"),
    image_files: list[UploadFile] | None = File(
        None,
        description="공간 사진 파일 목록(선택). 보내면 기존 공간 사진을 이 목록으로 교체합니다.",
    ),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """
    공간 등록 중 이미 생성된 공간에 화면별 값을 이어서 저장합니다.
    첫 저장에서 받은 공간 `id`를 path에 넣어 호출하세요.
    multipart/form-data로 `data`(SpaceCreateRequest JSON 문자열)와 `image_files`를 함께 보낼 수 있습니다.
    `request.status=draft`는 보낸 필드만 임시저장하고, `request.status=completed`는 공간 필수값 검증 후 공간 정보 입력 완료로 처리합니다.
    로그인 필요. 기존 completed 공간의 정보 수정은 본인 소유이면 허용하며, completed 상태를 유지합니다.
    공간 정보 입력 완료(`completed`) 시 DID 소유증명(vcType=2, legacy scType=4 포함)을 비동기로 요청합니다. 실제 검증은 공간 관리자 자격 행사 시점의 DID VP 검증 API에서 수행합니다.
    """
    uploaded_items: list[dict[str, Any]] = []
    persisted = False
    try:
        request = await _parse_space_request_from_http(http_request, data)
        filtered_image_files = _filter_space_image_files(image_files)
        is_complete = request.status == "completed"
        uploaded_items = await _upload_space_image_files(filtered_image_files, user_data["user_id"]) if filtered_image_files else []
        async for session in get_async_db():
            stmt = (
                select(Space)
                .where(Space.id == id, Space.deleted_at.is_(None))
                .with_for_update()
                .options(selectinload(Space.space_images), selectinload(Space.space_rule_sets))
            )
            result = await session.execute(stmt)
            space = result.scalar_one_or_none()
            if not space:
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})
            if space.status not in SPACE_STATUS_ALLOW_EDIT:
                rc = ResponseCodes.Space.DRAFT_FORBIDDEN
                raise HTTPException(status_code=403, detail={"code": rc.code, "content": rc.content})
            owner_id = f"u_{user_data['user_id']}"
            if space.owner_id != owner_id:
                rc = ResponseCodes.Space.DRAFT_FORBIDDEN
                raise HTTPException(status_code=403, detail={"code": rc.code, "content": rc.content})

            was_free = provider_management._is_space_free_policy(space)
            previous_status = space.status
            if previous_status == "completed":
                await _require_space_owner_did_verified(space, user_data)

            is_complete = previous_status == "completed" or request.status == "completed"
            just_completed = previous_status != "completed" and is_complete

            await _fill_coordinate_from_address_if_needed(request, existing_space=space)
            if is_complete:
                missing = _validate_required_merged(request, space)
                has_existing_images = _space_has_active_images(space)
                if not filtered_image_files and not has_existing_images:
                    missing.append("image_files")
                if missing:
                    rc = ResponseCodes.Space.REQUIRED_FIELDS_MISSING
                    raise HTTPException(
                        status_code=422,
                        detail={
                            "code": rc.code,
                            "content": _format_missing_fields_content(missing),
                            "missing_fields": missing,
                        },
                    )

            _apply_request_to_space(space, request)
            if filtered_image_files:
                await _replace_space_images(session, space, uploaded_items)
            # 이미 활성화된 공간의 정보 수정은 completed 상태를 유지한다.
            space.status = "completed" if is_complete else "draft"
            if is_complete and (just_completed or was_free):
                await provider_management.assert_paid_space_setup(session, int(user_data["user_id"]), space,
                    require_space_verification=previous_status == "completed" and was_free)
            await session.commit()
            persisted = True
            await session.refresh(space)
            await session.refresh(space, attribute_names=["space_images"])

            duplicate_completed_address = False
            if is_complete:
                duplicate_completed_address = await _has_duplicate_completed_address(
                    session,
                    address=space.address,
                    address_detail=space.address_detail,
                    exclude_space_id=space.id,
                )

            if is_complete and duplicate_completed_address:
                logger.warning(
                    "Space update completion pending review due to duplicate completed address: space_id=%s, address=%s",
                    space.id,
                    space.address,
                )
                response_message = message_with_code(
                    ResponseCodes.Space.DUPLICATE_ADDRESS_PENDING_REVIEW,
                    duplicate_address=True,
                    admin_review_required=True,
                    assets=_space_assets_payload(space),
                    components={},
                )
                return SpaceCreateResponse(success=True, message=response_message, id=space.id)

            if just_completed:
                background_tasks.add_task(issue_space_ownership_proof, space.id)
            elif previous_status == "completed" and is_complete:
                background_tasks.add_task(issue_space_ownership_proof, space.id, True)

            if is_complete:
                sync_result = await sync_space_to_apind(id, trigger="space_update_completed")
                logger.info("APind sync result after update-completed: space_id=%s result=%s", id, sync_result)

            if is_complete:
                response_message = message_with_code(ResponseCodes.Space.REGISTER_SUCCESS, assets=_space_assets_payload(space), components={})
            else:
                response_message = message_with_code(ResponseCodes.Space.DRAFT_SAVED, assets=_space_assets_payload(space), components={})
            return SpaceCreateResponse(success=True, message=response_message, id=space.id)

    except HTTPException:
        if not persisted:
            _cleanup_uploaded_space_items(uploaded_items)
        raise
    except (IntegrityError, DataError, StatementError) as e:
        if not persisted:
            _cleanup_uploaded_space_items(uploaded_items)
        logger.error(f"공간 수정 DB 오류: {e}")
        logger.error(f"Traceback: {traceback.format_exc()}")
        rc = ResponseCodes.Space.REGISTER_FAILED
        raise HTTPException(
            status_code=500,
            detail={"code": rc.code, "content": _extract_space_register_failure_content(e, rc.content)},
        )
    except Exception as e:
        if not persisted:
            _cleanup_uploaded_space_items(uploaded_items)
        logger.error(f"공간 수정 중 오류: {e}")
        logger.error(f"Traceback: {traceback.format_exc()}")
        rc = ResponseCodes.Space.REGISTER_FAILED
        raise HTTPException(
            status_code=500,
            detail={"code": rc.code, "content": _extract_space_register_failure_content(e, rc.content)},
        )


@router.get(
    "",
    response_model=SpaceListResponse,
    openapi_extra={
        "summary": "공간 검색/목록 (무한스크롤)",
        "x-summary-kr": "공간 검색/목록 (무한스크롤)",
        "description": (
            "공간 목록을 검색·필터링해서 가져옵니다. 무한스크롤: 첫 요청 `limit=5`, `offset=0` → 다음 페이지 `offset=5`, `offset=10` …\n\n"
            "**검색 소스 분기**:\n"
            "- `local_search=true`면 검색 서비스를 호출하지 않고 우리 DB만 조회합니다.\n"
            "- `local_search=false`면 검색 서비스 검색 결과를 사용합니다.\n"
            "- `local_search` 미전달 기본값은 검색어가 있으면 검색 서비스 검색, 검색어 없는 목록/칩 필터는 우리 DB 등록 공간을 사용합니다.\n\n"
            "**외부 검색 장애 대응**:\n"
            "- 검색 서비스 검색이 지정 시간 안에 응답하지 않거나 실패하면 우리 DB 로컬 검색 결과로 대체 반환합니다.\n\n"
            "**필터** (모두 선택):\n"
            "- **거리**: 검색어/상세 필터가 없을 때 latitude, longitude, distance_km 를 함께 보내면 해당 반경(km) 이내 공간만 조회.\n"
            "- 검색어(q) 또는 공간 유형/활동 목적/편의시설 필터가 있으면 위치 반경은 결과 제외 조건으로 쓰지 않고 distance_km 표시/가까운순 정렬용으로만 사용합니다.\n"
            "- **지도 화면 범위**: sw_lat, sw_lng, ne_lat, ne_lng를 함께 보내면 현재 화면 Bounding Box 안의 공간만 조회합니다. bbox가 있으면 로컬 DB 검색을 우선 사용합니다.\n"
            "- **공간 유형**: space_type = 실내 | 야외 | 옥상·발코니(또는 옥상). 생략 시 전체.\n"
            "- **활동 목적**: purpose = 미팅 | 요리 | 휴식 | 파티 (복수 가능).\n"
            "- **편의시설**: has_parking, pet_friendly, has_power_outlet = true 시 해당 조건 공간만.\n\n"
            "**정렬**:\n"
            "- sort=registered_desc 또는 created_desc: 등록순 최신.\n"
            "- sort=distance_asc: 현재 위치 기준 가까운순(latitude, longitude 필요).\n"
            "- sort=recommended: 평점/추천순. 검색 서비스 결과는 외부 추천 순서를 우선 보존합니다.\n\n"
            "주의: 260424 공간/규칙 등록 필드에는 활동 목적/편의시설 전용 저장 필드가 없습니다. "
            "해당 필터는 검색 서비스 검색 필터로 전달되며, 검색 서비스 장애 시 로컬 fallback에서는 기존/legacy 데이터가 있는 경우에만 제한적으로 판별합니다.\n\n"
            "결과가 없으면 total_count가 0이고 message에 코드 NO_SEARCH_RESULTS가 포함될 수 있습니다."
        ),
    },
)
async def search_spaces(
    q: str
    | None = Query(
        None,
        description="검색어. 공간 이름·주소·유형·스토리·우편번호·상세주소 중 포함된 공간만 조회. 없으면 전체 목록.",
    ),
    limit: int = Query(
        5,
        ge=1,
        le=100,
        description="한 페이지당 개수. 무한스크롤 시 5 권장. 최대 100.",
    ),
    offset: int = Query(
        0,
        ge=0,
        description="건너뛸 개수. 1페이지=0, 2페이지=limit, 3페이지=2*limit …",
    ),
    latitude: float | None = Query(None, description="현재 위치 위도. 거리 필터 시 longitude, distance_km 와 함께 보내세요."),
    longitude: float | None = Query(None, description="현재 위치 경도. 거리 필터 시 latitude, distance_km 와 함께 보내세요."),
    distance_km: float | None = Query(None, ge=0.1, le=50, description="검색 반경(km). latitude, longitude 와 함께 사용."),
    sw_lat: float | None = Query(None, description="현재 지도 화면 남서쪽 위도. sw_lng, ne_lat, ne_lng와 함께 전달 시 Bounding Box 검색"),
    sw_lng: float | None = Query(None, description="현재 지도 화면 남서쪽 경도"),
    ne_lat: float | None = Query(None, description="현재 지도 화면 북동쪽 위도"),
    ne_lng: float | None = Query(None, description="현재 지도 화면 북동쪽 경도"),
    space_type: str
    | None = Query(
        None,
        description="공간 유형: 실내 | 야외 | 옥상·발코니(또는 옥상). 생략 시 전체.",
    ),
    purpose: list[str] = Query(
        default_factory=list,
        description="활동 목적 (복수 가능): 미팅, 요리, 휴식, 파티.",
    ),
    has_parking: bool = Query(False, description="true면 주차 가능한 공간만"),
    pet_friendly: bool = Query(False, description="true면 반려동물 동반 가능 공간만"),
    has_power_outlet: bool = Query(False, description="true면 콘센트 있는 공간만"),
    sort: Literal["registered_desc", "created_desc", "distance_asc", "recommended"] = Query(
        "registered_desc",
        description="정렬: registered_desc/created_desc=등록순 최신, distance_asc=가까운순, recommended=추천순",
    ),
    local_search: bool | None = Query(
        None,
        description=(
            "true면 로컬 DB 검색만 수행. "
            "false면 검색 서비스 검색 사용. 미전달 시 검색어 없는 목록/칩 필터는 로컬 DB, 검색어 검색은 검색 서비스 사용."
        ),
    ),
    db: AsyncSession = Depends(get_async_db),
    user_data: dict | None = Depends(get_user_from_token_optional),
):
    """
    공간 목록/검색. 외부 API 검색을 호출한 뒤 결과를 우리 응답 형식으로 변환해 반환합니다.
    """
    try:
        use_external_filters = bool(
            (space_type and space_type.strip())
            or purpose
            or has_parking
            or pet_friendly
            or has_power_outlet
        )
        query_text = (q or "").strip()
        search_mode = bool(query_text or use_external_filters)
        effective_distance_km = None if search_mode else distance_km
        bounds = _map_bounds(sw_lat, sw_lng, ne_lat, ne_lng)
        # 검색어가 없는 목록/칩 필터는 앱에 등록된 공간 목록이 기준이므로 로컬 DB에서 필터링한다.
        if bounds is not None or local_search is True or (local_search is None and not query_text):
            return await _search_local_spaces_response(
                db,
                q=q,
                limit=limit,
                offset=offset,
                latitude=latitude,
                longitude=longitude,
                distance_km=distance_km,
                bounds=bounds,
                space_type=space_type,
                purpose=purpose,
                has_parking=has_parking,
                pet_friendly=pet_friendly,
                has_power_outlet=has_power_outlet,
                sort=sort,
            )

        query, filters, _top_k = api_and_d_mapper.our_search_params_to_api_and_d(
            q=q,
            limit=limit,
            space_type=space_type,
            latitude=latitude,
            longitude=longitude,
            distance_km=effective_distance_km,
            purpose=purpose if purpose else None,
            has_parking=has_parking,
            pet_friendly=pet_friendly,
            has_power_outlet=has_power_outlet,
        )
        # API&D 검색은 항상 최대치(20건) 조회 후, 우리 쪽에서 offset/limit 페이징 처리
        request_top_k = 20
        status_code, body = await api_and_d_client.search(query=query, filters=filters, top_k=request_top_k)
        if status_code != 200:
            logger.warning("API&D search failed: status=%s body=%s", status_code, body)
            logger.info("API&D search fallback to local DB: q=%s lat=%s lng=%s distance_km=%s", q, latitude, longitude, distance_km)
            return await _search_local_spaces_response(
                db,
                q=q,
                limit=limit,
                offset=offset,
                latitude=latitude,
                longitude=longitude,
                distance_km=distance_km,
                bounds=bounds,
                space_type=space_type,
                purpose=purpose,
                has_parking=has_parking,
                pet_friendly=pet_friendly,
                has_power_outlet=has_power_outlet,
                sort=sort,
            )
        results = body.get("results") if isinstance(body, dict) else []
        if not isinstance(results, list):
            results = []

        # API&D space_id를 문자열로 통일 (JSON에서 50이 int로 오면 DB 문자열 "50"과 매칭 실패 방지)
        api_and_d_space_ids = [str(r.get("space_id")) for r in results if r and r.get("space_id") is not None]
        our_spaces_by_space_id: dict = {}
        if api_and_d_space_ids:
            # API&D 결과의 space_id와 우리 Space.space_id로 매칭
            stmt = (
                select(Space)
                .where(Space.space_id.in_(api_and_d_space_ids), Space.deleted_at.is_(None), provider_available())
                .options(
                    selectinload(Space.space_characteristics).selectinload(SpaceCharacteristic.characteristic),
                    selectinload(Space.space_temporal_patterns).selectinload(SpaceTemporalPattern.temporal_pattern),
                    selectinload(Space.space_outcome_affordances).selectinload(SpaceOutcomeAffordance.outcome_affordance),
                    selectinload(Space.space_governance_modes).selectinload(SpaceGovernanceMode.governance_mode),
                    selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
                    selectinload(Space.space_images),
                    selectinload(Space.space_rule_sets),
                )
            )
            res = await db.execute(stmt)
            for s in res.scalars().unique().all():
                s.assets = _space_assets_payload(s)
                if s.space_id:
                    our_spaces_by_space_id[str(s.space_id)] = s

        # 우리 DB에 매칭되는 전체 결과를 먼저 만든 뒤, 우리 쪽 offset/limit으로 페이징
        matched_results = []
        seen_space_ids: set[str] = set()
        for r in results:
            if not isinstance(r, dict):
                continue
            ext_id = r.get("space_id")
            our_space = our_spaces_by_space_id.get(str(ext_id)) if ext_id is not None else None
            if our_space is None:
                continue
            _normalize_space_response_shape(our_space)
            mapped_item = api_and_d_mapper.api_and_d_search_result_to_our_item(r, our_space)
            mapped_item.update(space_link_pair(our_space.id))
            matched_results.append(mapped_item)
            if our_space.space_id:
                seen_space_ids.add(str(our_space.space_id))
            else:
                seen_space_ids.add(f"db:{our_space.id}")

        # q가 있으면 API&D 결과와 무관하게 로컬 DB 이름 매칭도 병합
        # (API&D가 일부 결과만 반환할 때, 로컬에 등록된 공간이 누락되지 않도록 보장)
        local_added_count = 0
        if (q or "").strip() and not use_external_filters:
            like_expr = f"%{(q or '').strip()}%"
            local_stmt = (
                select(Space)
                .where(Space.deleted_at.is_(None), Space.status == "completed", Space.name.ilike(like_expr), provider_available())
                .options(
                    selectinload(Space.space_characteristics).selectinload(SpaceCharacteristic.characteristic),
                    selectinload(Space.space_temporal_patterns).selectinload(SpaceTemporalPattern.temporal_pattern),
                    selectinload(Space.space_outcome_affordances).selectinload(SpaceOutcomeAffordance.outcome_affordance),
                    selectinload(Space.space_governance_modes).selectinload(SpaceGovernanceMode.governance_mode),
                    selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
                    selectinload(Space.space_images),
                    selectinload(Space.space_rule_sets),
                )
                .order_by(Space.created_at.desc())
            )
            local_res = await db.execute(local_stmt)
            for s in local_res.scalars().unique().all():
                dedupe_key = str(s.space_id) if s.space_id else f"db:{s.id}"
                if dedupe_key in seen_space_ids:
                    continue
                matched_results.append(_space_response(s))
                seen_space_ids.add(dedupe_key)
                local_added_count += 1

        logger.info(
            "Space search merged: q=%s api_and_d_results=%s mapped_results=%s local_added=%s total=%s",
            q,
            len(results),
            len(matched_results) - local_added_count,
            local_added_count,
            len(matched_results),
        )

        def get_item_value(item: Any, key: str, default: Any = None) -> Any:
            if isinstance(item, dict):
                return item.get(key, default)
            return getattr(item, key, default)

        def set_item_value(item: Any, key: str, value: Any) -> None:
            if isinstance(item, dict):
                item[key] = value
            else:
                setattr(item, key, value)

        def created_sort_value(item: Any) -> datetime:
            value = get_item_value(item, "created_at")
            if isinstance(value, datetime):
                return value
            if isinstance(value, str) and value:
                try:
                    return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
                except ValueError:
                    return datetime.min
            return datetime.min

        if latitude is not None and longitude is not None:
            distance_filtered_results = []
            for item in matched_results:
                coordinate = get_item_value(item, "coordinate") or {}
                try:
                    item_lat = float(coordinate.get("lat"))
                    item_lng = float(coordinate.get("lng"))
                except (AttributeError, TypeError, ValueError):
                    if effective_distance_km is not None or sort == "distance_asc":
                        continue
                    distance_filtered_results.append(item)
                    continue
                calculated_distance = round(_haversine_km(latitude, longitude, item_lat, item_lng), 2)
                if effective_distance_km is not None and calculated_distance > effective_distance_km:
                    continue
                set_item_value(item, "distance_km", calculated_distance)
                distance_filtered_results.append(item)
            matched_results = distance_filtered_results

        if sort == "distance_asc":
            matched_results.sort(
                key=lambda item: (
                    get_item_value(item, "distance_km") is None,
                    get_item_value(item, "distance_km", float("inf")) or float("inf"),
                    created_sort_value(item),
                )
            )
        elif sort in {"registered_desc", "created_desc"}:
            matched_results.sort(key=created_sort_value, reverse=True)
        # recommended는 API&D 결과 순서를 우선 보존한다.

        total_count = len(matched_results)
        items = matched_results[offset : offset + limit]
        message = message_with_code(ResponseCodes.Space.NO_SEARCH_RESULTS) if total_count == 0 else None
        return SpaceListResponse(
            items=items,
            total_count=total_count,
            limit=limit,
            offset=offset,
            message=message,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 검색 중 오류: {e}")
        logger.error(f"Traceback: {traceback.format_exc()}")
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/me",
    response_model=SpaceListResponse,
    openapi_extra={"summary": "내가 등록한 공간 목록", "x-summary-kr": "내가 등록한 공간 목록"},
)
async def get_my_spaces(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """로그인한 사용자가 등록한 공간만 조회합니다. 토큰에서 사용자 정보를 가져와 owner_id가 일치하는 공간 목록을 반환합니다. Authorization 필수."""
    try:
        owner_id = f"u_{user_data['user_id']}"
        async for session in get_async_db():
            stmt = (
                select(Space)
                .where(Space.owner_id == owner_id, Space.deleted_at.is_(None))
                .options(
                    selectinload(Space.space_characteristics).selectinload(SpaceCharacteristic.characteristic),
                    selectinload(Space.space_temporal_patterns).selectinload(SpaceTemporalPattern.temporal_pattern),
                    selectinload(Space.space_outcome_affordances).selectinload(SpaceOutcomeAffordance.outcome_affordance),
                    selectinload(Space.space_governance_modes).selectinload(SpaceGovernanceMode.governance_mode),
                    selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
                    selectinload(Space.space_images),
                    selectinload(Space.space_rule_sets),
                )
                .order_by(Space.created_at.desc())
            )
            result = await session.execute(stmt)
            spaces = result.scalars().unique().all()
            items = [_space_response(s) for s in spaces]
            total_count = len(items)
            return SpaceListResponse(
                items=items,
                total_count=total_count,
                limit=total_count,
                offset=0,
                message=message_with_code(ResponseCodes.Space.NO_SEARCH_RESULTS) if total_count == 0 else None,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"내 공간 목록 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/me/rule-change/proposals",
    response_model=SpaceOwnerRuleChangeProposalListResponse,
    description=(
        "[화면ID: RCA-01][화면명: Trust > 내 공간 룰 변경 제안 목록] "
        "공간 제공자가 등록한 모든 공간에 들어온 룰 변경 제안을 최신순으로 통합 조회합니다. "
        "단일 공간 기준 조회가 아니라 Trust 페이지 인입 목록용 API입니다. "
        "상세/결정은 응답의 detail_endpoint, decision_endpoint를 사용합니다. "
        "applied 상태의 detail_endpoint는 적용 기록 상세를 반환합니다."
    ),
    openapi_extra={"summary": "내 공간 전체 룰 변경 제안 목록", "x-summary-kr": "내 공간 전체 룰 변경 제안 목록", "x-screen-ids": ["RCA-01"]},
)
async def get_my_space_rule_change_proposals(
    status: Literal["all", "pending", "applied", "kept", "rework_requested"] = Query(
        "all",
        description="필터. all=전체, pending=검토 필요, applied=변경 승인, kept=유지, rework_requested=재검토",
    ),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    try:
        response_locale = normalize_locale(locale or accept_language)
        owner_id = f"u_{user_data['user_id']}"
        owner_user_id = int(user_data["user_id"])
        async for session in get_async_db():
            stmt = (
                select(Space)
                .where(Space.owner_id == owner_id, Space.deleted_at.is_(None))
                .options(selectinload(Space.space_rule_sets))
                .order_by(Space.updated_at.desc(), Space.id.desc())
            )
            result = await session.execute(stmt)
            spaces = list(result.scalars().all())

            items: list[SpaceOwnerRuleChangeProposalItem] = []
            # One transaction retains all these locks; every batch uses the same order.
            for space in sorted(spaces, key=lambda item: item.id):
                rule_sets = [rule for rule in (space.space_rule_sets or []) if rule.deleted_at is None]
                rule_set = next((rule for rule in rule_sets if rule.is_active), None) or (rule_sets[0] if rule_sets else None)
                if rule_set is None:
                    continue
                current_revision = await _current_rule_revision(session, rule_set)
                for deliberation in await _load_rule_change_deliberations(session, space.id):
                    detail = _build_rule_change_detail(space=space, rule_set=rule_set, deliberation=deliberation, current_revision=current_revision, can_apply=True, locale=response_locale)
                    if detail is None:
                        continue
                    proposal = detail.proposal
                    if status != "all" and proposal.status != status:
                        continue
                    items.append(
                        SpaceOwnerRuleChangeProposalItem(
                            **proposal.model_dump(),
                            space_id=space.id,
                            space_name=space.name,
                            space_address=space.address,
                            space_address_detail=space.address_detail,
                            detail_endpoint=_rule_change_detail_endpoint(space.id, proposal),
                            decision_endpoint=f"/api/spaces/{space.id}/rule-change/proposals/{proposal.proposal_id}/decision",
                        )
                    )
                for apind_proposal in await _load_apind_rule_change_proposals(session, space.id):
                    _, _, _, detail = await operating_history.get_apind_review(session, space.id, apind_proposal.apind_proposal_id, owner_user_id)
                    if detail is None:
                        continue
                    proposal = detail.proposal
                    if status != "all" and proposal.status != status:
                        continue
                    items.append(
                        SpaceOwnerRuleChangeProposalItem(
                            **proposal.model_dump(),
                            space_id=space.id,
                            space_name=space.name,
                            space_address=space.address,
                            space_address_detail=space.address_detail,
                            detail_endpoint=_rule_change_detail_endpoint(space.id, proposal),
                            decision_endpoint=f"/api/spaces/{space.id}/rule-change/proposals/{proposal.proposal_id}/decision",
                        )
                    )

                for candidate in await operating_history.refresh_proposals(session, space, rule_set):
                    proposal = operating_history.proposal_detail(candidate, rule_set, current_revision).proposal
                    if status != "all" and proposal.status != status:
                        continue
                    items.append(SpaceOwnerRuleChangeProposalItem(**proposal.model_dump(), space_id=space.id,
                        space_name=space.name, space_address=space.address, space_address_detail=space.address_detail,
                        detail_endpoint=f"/api/spaces/{space.id}/rule-change/proposals/{proposal.proposal_id}",
                        decision_endpoint=f"/api/spaces/{space.id}/rule-change/proposals/{proposal.proposal_id}/decision"))
            await session.commit()

            items.sort(key=lambda item: _rule_change_sort_datetime(item.created_at), reverse=True)
            total_count = len(items)
            paged_items = items[offset : offset + limit]
            pending_count = sum(1 for item in items if item.status == "pending")
            return SpaceOwnerRuleChangeProposalListResponse(
                owner_user_id=owner_user_id,
                items=paged_items,
                total_count=total_count,
                pending_count=pending_count,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"내 공간 룰 변경 제안 목록 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get("/{id}", response_model=SpaceResponse, openapi_extra={"summary": "공간 상세 조회"})
async def get_space(
    id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
    user_data: dict | None = Depends(get_user_from_token_optional),
):
    """
    공간 상세 정보를 조회합니다. 공개(활성) 공간은 로그인 없이 조회 가능하고, 임시저장/미공개 공간은 본인(소유자)만 조회할 수 있습니다.
    응답에는 공간등록자(owner_profile)와 해당 공간에 연결된 활성 피어그룹(peer_groups) 정보가 포함됩니다.
    """
    try:
        stmt = (
            select(Space)
            .where(Space.id == id, Space.deleted_at.is_(None), space_readable((user_data or {}).get("user_id")))
            .options(
                selectinload(Space.space_characteristics).selectinload(SpaceCharacteristic.characteristic),
                selectinload(Space.space_temporal_patterns).selectinload(SpaceTemporalPattern.temporal_pattern),
                selectinload(Space.space_outcome_affordances).selectinload(SpaceOutcomeAffordance.outcome_affordance),
                selectinload(Space.space_governance_modes).selectinload(SpaceGovernanceMode.governance_mode),
                selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
                selectinload(Space.space_images),
                selectinload(Space.space_rule_sets),
            )
        )
        result = await db.execute(stmt)
        space = result.scalar_one_or_none()

        if not space:
            rc = ResponseCodes.Space.NOT_FOUND
            raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})
        if space.status in SPACE_STATUS_PRIVATE:
            if not user_data or space.owner_id != f"u_{user_data['user_id']}":
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

        # SpaceImage를 assets(type/key/url) 형태로 변환
        space.assets = _space_assets_payload(space)

        # 공간등록자 요약 정보
        owner_profile = None
        owner_raw = (space.owner_id or "").strip()
        if owner_raw.startswith("u_"):
            owner_user_id_raw = owner_raw.replace("u_", "", 1)
            if owner_user_id_raw.isdigit():
                owner_user_id = int(owner_user_id_raw)
                owner_stmt = select(User).where(User.id == owner_user_id, User.deleted_at.is_(None))
                owner_result = await db.execute(owner_stmt)
                owner = owner_result.scalar_one_or_none()
                if owner:
                    owner_profile = SpaceOwnerSummary(
                        user_id=owner.id,
                        nickname=owner.nickname,
                        profile_image=owner.profile_image,
                        score=owner.score,
                        level=owner.level,
                        introduce=owner.introduce,
                    )

        # 이 공간과 연결된 활성 피어그룹 목록
        peer_groups_stmt = (
            select(PeerGroup)
            .where(
                PeerGroup.space_id == space.id,
                PeerGroup.deleted_at.is_(None),
                PeerGroup.status == "ACTIVE",
            )
            .order_by(PeerGroup.created_at.desc(), PeerGroup.id.desc())
        )
        peer_groups_result = await db.execute(peer_groups_stmt)
        peer_groups_rows = list(peer_groups_result.scalars().all())
        peer_groups = [
            SpacePeerGroupSummary(
                peer_group_id=row.id,
                group_name=row.group_name,
                description=row.description,
                tags=[str(t) for t in (row.tags or []) if t is not None],
                address=row.address,
                member_count=int(row.current_member_count or 0),
            )
            for row in peer_groups_rows
        ]

        space.owner_profile = owner_profile
        space.peer_groups = peer_groups

        logger.info(
            f"Space 조회 성공: id={id}, space_id={space.space_id}, name={space.name}, "
            f"characteristics={len(space.characteristics)}, "
            f"outcome_affordances={len(space.outcome_affordances)}, "
            f"norms={len(space.norms)}"
        )

        return _space_response(space, normalize_locale(locale or accept_language))

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 조회 중 오류: {e}")
        logger.error(f"Traceback: {traceback.format_exc()}")
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/{id}/profile-summary",
    response_model=SpaceProfileSummaryResponse,
    openapi_extra={
        "summary": "[공간] 프로필/마이페이지 운영 요약",
        "x-summary-kr": "[공간] 프로필/마이페이지 운영 요약",
        "description": (
            "Figma SPACE-D-03/C15/MYPAGE-01에서 필요한 공간 운영 집계 API입니다. "
            "공개 이벤트 수, 진행중 이벤트 수, 최근 이벤트, 후기 평균, 재방문/긍정 경험 지표, 평균 체류 시간, 후기 태그를 반환합니다."
        ),
    },
)
async def get_space_profile_summary(
    id: int,
    event_limit: int = Query(4, ge=1, le=20, description="최근 이벤트 목록 개수"),
    db: AsyncSession = Depends(get_async_db),
    user_data: dict | None = Depends(get_user_from_token_optional),
):
    try:
        stmt_space = (
            select(Space)
            .options(selectinload(Space.space_images))
            .where(Space.id == id, Space.deleted_at.is_(None), space_readable((user_data or {}).get("user_id")))
        )
        result = await db.execute(stmt_space)
        space = result.scalar_one_or_none()
        if not space:
            rc = ResponseCodes.Space.NOT_FOUND
            raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

        is_owner = user_data and space.owner_id == f"u_{user_data['user_id']}"
        if space.status in SPACE_STATUS_PRIVATE and not is_owner:
            rc = ResponseCodes.Space.NOT_FOUND
            raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

        return await _build_space_profile_summary(db, space=space, event_limit=event_limit)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 프로필 요약 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/{id}/feedback/reviews",
    response_model=SpaceFeedbackReviewListResponse,
    openapi_extra={
        "summary": "[공간] 피드백 탭 통합 조회",
        "x-summary-kr": "[공간] 피드백 탭 통합 조회",
        "description": (
            "공간 상세(C15 피드백 탭)에서 사용하는 통합 조회 API입니다. "
            "결제 대기/결제 완료/진행중/완료 이벤트 목록, 진행중 이벤트 수, 이용자 평점 요약, 이용자 후기 목록을 한 번에 반환합니다. "
            "기존 FE 호환을 위해 items, total_count, average_overall_rating 필드는 유지됩니다."
        ),
    },
)
async def get_space_feedback_reviews(
    id: int,
    limit: int = Query(20, ge=1, le=100, description="한 페이지 후기 개수"),
    offset: int = Query(0, ge=0, description="페이지 오프셋"),
    event_limit: int = Query(4, ge=1, le=20, description="피드백 탭에 함께 내려줄 이벤트 목록 개수"),
    event_offset: int = Query(0, ge=0, description="이벤트 목록 오프셋"),
    db: AsyncSession = Depends(get_async_db),
    user_data: dict | None = Depends(get_user_from_token_optional),
):
    """
    공간별 피드백 탭 통합 조회.
    - completed 공간: 공개 조회 가능
    - draft 공간: 소유자만 조회 가능
    """
    try:
        stmt_space = (
            select(Space)
            .options(selectinload(Space.space_images))
            .where(Space.id == id, Space.deleted_at.is_(None), space_readable((user_data or {}).get("user_id")))
        )
        r_space = await db.execute(stmt_space)
        space = r_space.scalar_one_or_none()
        if not space:
            rc = ResponseCodes.Space.NOT_FOUND
            raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

        is_owner = user_data and space.owner_id == f"u_{user_data['user_id']}"
        if space.status in SPACE_STATUS_PRIVATE and not is_owner:
            rc = ResponseCodes.Space.NOT_FOUND
            raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

        space_assets = _space_assets_payload(space)
        thumbnail_url = space_assets[0].get("url") if space_assets else None

        public_event_lifecycle_statuses = ("PAYMENT_PENDING", "PAYMENT_COMPLETED", "EVENT_IN_PROGRESS", "EVENT_COMPLETED")
        event_where = (
            Event.space_id == id,
            Event.deleted_at.is_(None),
            Event.lifecycle_status.in_(public_event_lifecycle_statuses),
        )
        event_total_stmt = select(func.count(Event.id)).where(*event_where)
        event_total_count = int((await db.execute(event_total_stmt)).scalar() or 0)

        in_progress_stmt = select(func.count(Event.id)).where(
            *event_where,
            Event.lifecycle_status == "EVENT_IN_PROGRESS",
        )
        in_progress_count = int((await db.execute(in_progress_stmt)).scalar() or 0)

        event_rows_stmt = (
            select(Event)
            .where(*event_where)
            .order_by(Event.activity_date.desc(), Event.start_time.desc().nullslast(), Event.id.desc())
            .limit(event_limit)
            .offset(event_offset)
        )
        event_rows = list((await db.execute(event_rows_stmt)).scalars().all())
        event_items = [
            SpaceFeedbackEventItem(
                event_id=event.id,
                title=event.title,
                activity_date=event.activity_date,
                activity_end_date=event.activity_end_date,
                start_time=event.start_time,
                end_time=event.end_time,
                schedule_label=_space_event_schedule_label(event),
                status=event.status,
                lifecycle_status=event.lifecycle_status,
                expected_participants=event.expected_participants,
                thumbnail_url=thumbnail_url,
            )
            for event in event_rows
        ]
        event_summary = SpaceFeedbackEventSummary(
            total_count=event_total_count,
            in_progress_count=in_progress_count,
            items=event_items,
            limit=event_limit,
            offset=event_offset,
        )

        base_where = (
            Event.space_id == id,
            Event.deleted_at.is_(None),
            EventReview.deleted_at.is_(None),
            User.deleted_at.is_(None),
        )
        stmt_reviews = (
            select(EventReview, Event, User)
            .join(Event, Event.id == EventReview.event_id)
            .join(User, User.id == EventReview.user_id)
            .where(*base_where)
            .order_by(EventReview.created_at.desc(), EventReview.id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await db.execute(stmt_reviews)).all()

        total_stmt = (
            select(func.count(EventReview.id))
            .join(Event, Event.id == EventReview.event_id)
            .join(User, User.id == EventReview.user_id)
            .where(*base_where)
        )
        total_count = int((await db.execute(total_stmt)).scalar() or 0)

        avg_stmt = (
            select(func.avg(EventReview.overall_experience_rating))
            .join(Event, Event.id == EventReview.event_id)
            .join(User, User.id == EventReview.user_id)
            .where(*base_where)
        )
        avg_value = (await db.execute(avg_stmt)).scalar()
        average_overall_rating = round(float(avg_value), 2) if avg_value is not None else None

        fit_stmt = (
            select(
                func.count(EventReview.id),
                func.count(EventReview.id).filter(EventReview.space_suitability == "good_fit"),
            )
            .join(Event, Event.id == EventReview.event_id)
            .join(User, User.id == EventReview.user_id)
            .where(*base_where)
        )
        fit_total, fit_positive = (await db.execute(fit_stmt)).one()
        positive_experience_rate = None
        if fit_total:
            positive_experience_rate = round((int(fit_positive or 0) / int(fit_total)) * 100, 1)

        experience_rows_stmt = (
            select(EventReview.atmosphere_keywords, Event)
            .join(Event, Event.id == EventReview.event_id)
            .join(User, User.id == EventReview.user_id)
            .where(*base_where)
        )
        experience_rows = (await db.execute(experience_rows_stmt)).all()
        keyword_counter: Counter[str] = Counter()
        durations: list[float] = []
        for keywords, event in experience_rows:
            if isinstance(keywords, list):
                keyword_counter.update(str(keyword) for keyword in keywords if keyword)
            duration = _event_duration_hours(event)
            if duration is not None:
                durations.append(duration)
        top_keywords = [keyword for keyword, _count in keyword_counter.most_common(6)]
        average_stay_hours = round(sum(durations) / len(durations), 1) if durations else None

        user_experience = SpaceFeedbackExperienceSummary(
            average_rating=average_overall_rating,
            review_count=total_count,
            positive_experience_rate=positive_experience_rate,
            average_stay_hours=average_stay_hours,
            top_keywords=top_keywords,
        )

        items: list[SpaceFeedbackReviewItem] = []
        for review, event, reviewer in rows:
            items.append(
                SpaceFeedbackReviewItem(
                    review_id=review.id,
                    event_id=event.id,
                    event_title=event.title,
                    activity_date=event.activity_date,
                    reviewer_user_id=reviewer.id,
                    reviewer_name=reviewer.nickname or reviewer.email,
                    overall_experience_rating=review.overall_experience_rating,
                    space_suitability=review.space_suitability,
                    one_line_comment=review.one_line_comment,
                    atmosphere_keywords=review.atmosphere_keywords or [],
                    space_rating=review.space_rating,
                    content_rating=review.content_rating,
                    operation_rating=review.operation_rating,
                    food_rating=review.food_rating,
                    operation_adjustment_feedback=review.operation_adjustment_feedback,
                    final_open_comments=review.final_open_comments,
                    created_at=review.created_at,
                )
            )

        return SpaceFeedbackReviewListResponse(
            event_summary=event_summary,
            user_experience=user_experience,
            items=items,
            total_count=total_count,
            limit=limit,
            offset=offset,
            average_overall_rating=average_overall_rating,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 이용 후기 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.delete(
    "/{id}",
    response_model=SpaceCreateResponse,
    openapi_extra={
        "summary": "공간 삭제 (소프트 삭제)",
        "x-summary-kr": "공간 삭제 (소프트 삭제)",
        "description": "우리 DB 공간을 먼저 소프트 삭제하고 즉시 응답합니다. 검색 서비스 공간 삭제 동기화와 소유증명(vcType=2) 폐기는 응답 후 백그라운드로 수행합니다.",
    },
)
@router.delete(
    "/{id}/",
    response_model=SpaceCreateResponse,
    include_in_schema=False,
)
async def delete_space(
    id: int,
    background_tasks: BackgroundTasks,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """
    내가 등록한 공간을 삭제합니다. 본인 소유 공간만 삭제 가능하며, 로그인(Authorization)이 필요합니다. 삭제된 공간은 목록·상세에서 보이지 않습니다.
    """
    try:
        async for session in get_async_db():
            stmt = select(Space).where(Space.id == id, Space.deleted_at.is_(None))
            result = await session.execute(stmt)
            space = result.scalar_one_or_none()

            if not space:
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

            owner_id = f"u_{user_data['user_id']}"
            if space.owner_id != owner_id:
                rc = ResponseCodes.Space.DELETE_FORBIDDEN
                raise HTTPException(status_code=403, detail={"code": rc.code, "content": rc.content})
            await _require_space_owner_did_verified(space, user_data)

            # TODO: 예약/이벤트 존재 시 삭제 불가 등 추가 조건 검토 후 여기서 검사

            # Soft delete: deleted_at 설정 (서비스 전역 정책)
            space.deleted_at = datetime.utcnow()
            await session.commit()

            background_tasks.add_task(revoke_space_ownership_proof, id, "space_deleted")

            if space.space_id:
                if background_tasks is not None:
                    background_tasks.add_task(sync_space_to_apind, id, force_operation="delete", trigger="space_delete")
                    logger.info("APind delete sync queued: space_id=%s space_code=%s", id, space.space_id)
                else:
                    sync_result = await sync_space_to_apind(id, force_operation="delete", trigger="space_delete")
                    logger.info("APind sync result after delete: space_id=%s result=%s", id, sync_result)

            logger.info(f"Space soft-deleted: id={id}, space_id={space.space_id}, owner_id={owner_id}")
            response_message = message_with_code(ResponseCodes.Space.DELETE_SUCCESS, assets=[], components={})
            return SpaceCreateResponse(success=True, message=response_message, id=space.id)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 삭제 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.post(
    "/{id}/rules/",
    response_model=SpaceRuleSetResponse,
    include_in_schema=False,
)
@router.post(
    "/{id}/rules",
    response_model=SpaceRuleSetResponse,
    openapi_extra={
        "summary": "공간 규칙 등록/저장",
        "x-summary-kr": "공간 규칙 등록/저장",
        "x-changelog": "space.id 기준 규칙 1건만 유지. status(draft/completed), registration_stage(enum), is_active(boolean) 사용.",
        "description": (
            "[규칙등록] 공간 규칙 저장 API. FE 화면별 저장을 위해 registration_stage를 그대로 전송합니다.\n\n"
            "핵심 필드: status, registration_stage, outcome_description, outcome_keywords, admin_rules, is_active\n"
            "is_active=true면 규칙/공간 상태가 completed로 전환됩니다. draft 공간의 등록 중 규칙 저장은 소유증명 VP 검증 전에 허용하고, "
            "이미 completed인 운영 공간의 규칙 수정은 소유증명 VP 검증을 요구합니다.\n\n"
            f"{SPACE_RULE_FIELD_TABLE_DESCRIPTION}"
        ),
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "examples": {
                        "rules_draft_save": {
                            "summary": "규칙 임시저장",
                            "value": {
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
                                    "provided_equipment": ["빔 프로젝터", "무선 마이크"],
                                    "food_policy": "간단한 다과 허용",
                                    "pricing": {
                                        "base_fee_per_hour": 15000,
                                        "is_free": False,
                                        "extra_person_base_count": 4,
                                        "extra_person_fee": 5000,
                                        "discount_policy": ["장기 예약 할인", "커뮤니티 기여 멤버 할인"]
                                    }
                                }
                            },
                        },
                        "rules_finalize": {
                            "summary": "규칙 최종활성화(완료)",
                            "value": {
                                "status": "completed",
                                "registration_stage": "final_review",
                                "is_active": True
                            },
                        },
                    }
                }
            },
        },
    },
)
async def create_or_update_space_rules(
    id: int,
    request: SpaceRuleSetCreateRequest,
    background_tasks: BackgroundTasks,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
):
    """
    공간 `id`에 해당하는 규칙 1건을 생성하거나 수정합니다. 공간 상태가 `draft` 또는 `completed`일 때 호출 가능합니다.
    규칙은 `status(draft/completed)`와 `registration_stage(enum)`를 가지며, FE는 현재 완료한 화면 enum을 그대로 보낼 수 있습니다.
    `is_active=true`가 오면 규칙과 공간의 `status`를 둘 다 `completed`로 전환합니다.
    이미 활성화된 규칙은 `is_active`를 생략해도 active/completed 상태를 유지합니다.
    """
    try:
        response_locale = normalize_locale(locale or accept_language)
        owner_id = f"u_{user_data['user_id']}"
        async with AsyncSessionLocal() as session:
            stmt = select(Space).where(Space.id == id, Space.deleted_at.is_(None)).options(selectinload(Space.space_rule_sets))
            result = await session.execute(stmt)
            space = result.scalar_one_or_none()
            if not space:
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})
            if space.owner_id != owner_id:
                rc = ResponseCodes.Space.RULES_FORBIDDEN
                raise HTTPException(status_code=403, detail={"code": rc.code, "content": rc.content})
            if space.status not in SPACE_STATUS_ALLOW_RULE_EDIT:
                rc = ResponseCodes.Space.RULES_FORBIDDEN
                raise HTTPException(status_code=403, detail={"code": rc.code, "content": rc.content})

            if space.status == "completed":
                await _require_space_owner_did_verified(space, user_data)

            provider_was_free = provider_management._is_space_free_policy(space)
            provider_was_completed = space.status == "completed"
            stmt_existing = select(SpaceRuleSet).where(
                SpaceRuleSet.space_id == id,
                SpaceRuleSet.deleted_at.is_(None),
            )
            r2 = await session.execute(stmt_existing)
            existing = r2.scalar_one_or_none()

            is_active_provided = "is_active" in request.model_fields_set
            if (
                existing
                and existing.is_active
                and space.status == "completed"
                and is_active_provided
                and request.is_active is False
            ):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "SPACE_RULE_DEACTIVATION_FORBIDDEN",
                        "content": "운영 중인 공간은 규칙 자동저장으로 임시 상태로 전환할 수 없습니다. 기존 규칙은 활성 상태로 저장해 주세요.",
                    },
                )
            activate = bool(request.is_active) if is_active_provided else bool(
                (existing and existing.is_active) or space.status == "completed"
            )
            duplicate_review_message: dict[str, Any] | None = None
            if activate and space.status == "draft":
                missing = _validate_space_required_for_activation(space)
                if missing:
                    rc = ResponseCodes.Space.REQUIRED_FIELDS_MISSING
                    raise HTTPException(
                        status_code=422,
                        detail={
                            "code": rc.code,
                            "content": _format_missing_fields_content(missing),
                            "missing_fields": missing,
                        },
                    )
                duplicate_address = await _has_duplicate_completed_address(
                    session,
                    address=space.address,
                    address_detail=space.address_detail,
                    exclude_space_id=space.id,
                )
                if duplicate_address:
                    logger.warning(
                        "Space rules activation blocked by duplicate completed address: space_id=%s, address=%s",
                        space.id,
                        space.address,
                    )
                    activate = False
                    duplicate_review_message = message_with_code(
                        ResponseCodes.Space.DUPLICATE_ADDRESS_PENDING_REVIEW,
                        duplicate_address=True,
                        admin_review_required=True,
                    )
            rule_status = "completed" if activate else "draft"
            if existing and not any(
                [
                    request.registration_stage,
                    request.status,
                    request.outcome_description,
                    request.outcome_keywords,
                    request.admin_rules,
                ]
            ):
                before_snapshot = _rule_set_snapshot(existing)
                existing_was_active = bool(existing.is_active)
                should_record_history = existing.is_active and space.status == "completed"
                if activate:
                    existing.is_active = True
                    existing.status = "completed"
                    space.status = "completed"
                    _apply_operation_period_to_space(space, existing.admin_rules)
                    _apply_operation_hours_to_space(space, existing.admin_rules)
                    _apply_capacity_rules_to_space(space, existing.admin_rules)
                    _apply_entry_notice_to_space(space, existing.admin_rules)
                after_snapshot = _rule_set_snapshot(existing)
                before_changed, after_changed = _rule_set_history_diff(before_snapshot, after_snapshot)
                if activate and not existing_was_active:
                    await _ensure_initial_rule_revision(
                        session,
                        rule_set=existing,
                        snapshot=after_snapshot,
                        created_by_user_id=int(user_data["user_id"]),
                    )
                elif should_record_history and after_changed:
                    session.add(
                        SpaceRuleSetHistory(
                            space_rule_set_id=existing.id,
                            before=before_changed,
                            after=after_changed,
                        )
                    )
                if activate:
                    await provider_management.assert_paid_rule_setup(session, int(user_data["user_id"]), space, existing,
                        was_free=provider_was_free, was_completed=provider_was_completed)
                await session.commit()
                await session.refresh(existing)
                if activate:
                    if background_tasks is not None:
                        background_tasks.add_task(sync_space_to_apind, id, trigger="space_rules_activate")
                        logger.info("APind sync queued after rules activate: space_id=%s", id)
                    else:
                        sync_result = await sync_space_to_apind(id, trigger="space_rules_activate")
                        logger.info("APind sync result after rules activate: space_id=%s result=%s", id, sync_result)
                return _rule_set_response(existing, message=duplicate_review_message, locale=response_locale)

            if existing:
                before_snapshot = _rule_set_snapshot(existing)
                existing_was_active = bool(existing.is_active)
                space_was_completed = space.status == "completed"
                should_record_history = existing.is_active and space.status == "completed"
                if request.registration_stage is not None:
                    existing.registration_stage = request.registration_stage
                existing.status = rule_status
                if request.outcome_description is not None:
                    existing.outcome_description = request.outcome_description
                merged_admin_rules = _merge_rule_payload(request, existing.admin_rules)
                if merged_admin_rules is not None:
                    _apply_operation_period_to_space(space, merged_admin_rules)
                    _apply_operation_hours_to_space(space, merged_admin_rules)
                    _apply_capacity_rules_to_space(space, merged_admin_rules)
                    _apply_entry_notice_to_space(space, merged_admin_rules)
                    existing.admin_rules = merged_admin_rules
                existing.is_active = activate
                space.status = "completed" if activate else "draft"
                after_snapshot = _rule_set_snapshot(existing)
                before_changed, after_changed = _rule_set_history_diff(before_snapshot, after_snapshot)
                is_final_review = request.registration_stage == "final_review"
                rule_content_changed = _rule_content_changed(before_snapshot, after_snapshot)

                if activate and not existing_was_active:
                    await _ensure_initial_rule_revision(
                        session,
                        rule_set=existing,
                        snapshot=after_snapshot,
                        created_by_user_id=int(user_data["user_id"]),
                    )
                elif existing_was_active and space_was_completed and rule_content_changed and not is_final_review:
                    # 다단계 자동저장 중 첫 변경 전 상태를 보관한다. 마지막 검토 화면에서만 단일 OWNER_EDIT 버전을 남긴다.
                    if existing.owner_edit_base_snapshot is None:
                        existing.owner_edit_base_snapshot = deepcopy(before_snapshot)
                    if after_changed:
                        session.add(
                            SpaceRuleSetHistory(
                                space_rule_set_id=existing.id,
                                before=before_changed,
                                after=after_changed,
                            )
                        )
                elif existing_was_active and space_was_completed and is_final_review and (
                    existing.owner_edit_base_snapshot is not None or rule_content_changed
                ):
                    revision_before = (
                        deepcopy(existing.owner_edit_base_snapshot)
                        if isinstance(existing.owner_edit_base_snapshot, dict)
                        else before_snapshot
                    )
                    revision_after = deepcopy(after_snapshot)
                    revision_after["space_rule_change"] = {
                        "decision": "APPLY",
                        "source": RULE_CHANGE_TYPE_OWNER_EDIT,
                        "title": "공간 제공자 규칙 수정",
                        "summary": "공간 제공자가 규칙 수정을 확정했습니다.",
                        "changed_fields": [
                            key
                            for key in (revision_before.get("admin_rules") or {}).keys() | (revision_after.get("admin_rules") or {}).keys()
                            if (revision_before.get("admin_rules") or {}).get(key) != (revision_after.get("admin_rules") or {}).get(key)
                        ],
                        "decided_at": datetime.utcnow().isoformat(),
                        "decided_by": int(user_data["user_id"]),
                    }
                    await _record_versioned_rule_change(
                        session,
                        rule_set=existing,
                        change_type=RULE_CHANGE_TYPE_OWNER_EDIT,
                        before_snapshot=revision_before,
                        after_snapshot=revision_after,
                        created_by_user_id=int(user_data["user_id"]),
                    )
                    existing.owner_edit_base_snapshot = None
                elif should_record_history and after_changed:
                    session.add(
                        SpaceRuleSetHistory(
                            space_rule_set_id=existing.id,
                            before=before_changed,
                            after=after_changed,
                        )
                    )
                if activate:
                    await provider_management.assert_paid_rule_setup(session, int(user_data["user_id"]), space, existing,
                        was_free=provider_was_free, was_completed=provider_was_completed)
                await session.commit()
                await session.refresh(existing)
                rule_set = existing
            else:
                rule_set = SpaceRuleSet(
                    space_id=id,
                    status=rule_status,
                    registration_stage=request.registration_stage,
                    outcome_description=request.outcome_description,
                    admin_rules=_merge_rule_payload(request),
                    is_active=activate,
                )
                _apply_operation_period_to_space(space, rule_set.admin_rules)
                _apply_operation_hours_to_space(space, rule_set.admin_rules)
                _apply_capacity_rules_to_space(space, rule_set.admin_rules)
                _apply_entry_notice_to_space(space, rule_set.admin_rules)
                session.add(rule_set)
                space.status = "completed" if activate else "draft"
                await session.flush()
                if activate:
                    await _ensure_initial_rule_revision(
                        session,
                        rule_set=rule_set,
                        snapshot=_rule_set_snapshot(rule_set),
                        created_by_user_id=int(user_data["user_id"]),
                    )
                if activate:
                    await provider_management.assert_paid_rule_setup(session, int(user_data["user_id"]), space, rule_set,
                        was_free=provider_was_free, was_completed=provider_was_completed)
                await session.commit()
                await session.refresh(rule_set)

            if activate:
                if background_tasks is not None:
                    background_tasks.add_task(sync_space_to_apind, id, trigger="space_rules_activate")
                    logger.info("APind sync queued after rules activate: space_id=%s", id)
                else:
                    sync_result = await sync_space_to_apind(id, trigger="space_rules_activate")
                    logger.info("APind sync result after rules activate: space_id=%s result=%s", id, sync_result)

            logger.info(f"Space rules saved: space id={id}, rule_set_id={rule_set.id}, activate={activate}")
            return _rule_set_response(rule_set, message=duplicate_review_message, locale=response_locale)
    except HTTPException:
        raise
    except ValueError as e:
        logger.info("공간 규칙 저장 입력값 검증 실패: %s", e)
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_OPERATION_HOURS", "content": str(e)},
        ) from e
    except Exception as e:
        logger.error(f"공간 규칙 저장 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


def _rule_set_response(
    rule_set: SpaceRuleSet,
    message: dict[str, Any] | None = None,
    locale: str | None = None,
) -> SpaceRuleSetResponse:
    raw_admin_rules = rule_set.admin_rules if isinstance(rule_set.admin_rules, dict) else None
    admin_rules = _normalized_admin_rules(raw_admin_rules)
    return SpaceRuleSetResponse(
        id=rule_set.id,
        space_id=rule_set.space_id,
        status=rule_set.status,
        registration_stage=rule_set.registration_stage,
        is_active=rule_set.is_active,
        outcome_description=rule_set.outcome_description,
        outcome_keywords=_rule_outcome_keywords(raw_admin_rules),
        admin_rules=_localize_admin_rules_for_display(admin_rules, locale),
        message=message,
        created_at=rule_set.created_at.isoformat() if rule_set.created_at else None,
        updated_at=rule_set.updated_at.isoformat() if rule_set.updated_at else None,
    )


def _rule_set_history_response(history: SpaceRuleSetHistory) -> SpaceRuleSetHistoryResponse:
    revision = _rule_revision_payload(history) if history.change_type in RULE_CHANGE_TYPES else None
    return SpaceRuleSetHistoryResponse(
        id=history.id,
        space_rule_set_id=history.space_rule_set_id,
        before=history.before,
        after=history.after,
        major_version=history.major_version,
        minor_version=history.minor_version,
        version=revision["version"] if revision else None,
        parent_revision_id=history.parent_revision_id,
        change_type=history.change_type,
        created_by_user_id=history.created_by_user_id,
        created_at=history.created_at.isoformat() if history.created_at else None,
    )


RULE_CHANGE_FIELD_LABELS: dict[str, str] = {
    "operation_start": "운영 시작",
    "operation_end": "운영 종료",
    "operation_period": "운영 기간",
    "operation_hours": "운영시간",
    "opening_hours": "운영시간",
    "quiet_hours": "정숙 시간",
    "max_capacity": "최대 인원",
    "min_capacity": "최소 인원",
    "noise_level": "소음 수준",
    "allowed_decibel": "소음 기준",
    "equipment_types": "사용 장비",
    "restricted_equipment": "사용 제한 장비",
    "provided_equipment": "제공 장비",
    "cleanup_items": "사용 후 정리",
    "food_policy": "음식 규칙",
    "food_policy_code": "음식 규칙",
    "alcohol_policy": "음주 규칙",
    "alcohol_policy_code": "음주 규칙",
    "entry_method": "출입 방식",
    "entry_notice": "별도 출입 공지",
    "approval_method": "승인 방식",
}

RULE_CHANGE_FIELD_LABELS_EN: dict[str, str] = {
    "operation_start": "Opening time",
    "operation_end": "Closing time",
    "operation_period": "Operation period",
    "operation_hours": "Operating hours",
    "opening_hours": "Operating hours",
    "quiet_hours": "Quiet hours",
    "max_capacity": "Maximum capacity",
    "min_capacity": "Minimum capacity",
    "noise_level": "Noise level",
    "allowed_decibel": "Noise limit",
    "equipment_types": "Equipment",
    "restricted_equipment": "Restricted equipment",
    "provided_equipment": "Provided equipment",
    "cleanup_items": "Cleanup items",
    "food_policy": "Food policy",
    "food_policy_code": "Food policy",
    "alcohol_policy": "Alcohol policy",
    "alcohol_policy_code": "Alcohol policy",
    "entry_method": "Entry method",
    "entry_notice": "Entry notice",
    "approval_method": "Approval method",
}

RULE_CHANGE_VALUE_EN_TEXT: dict[str, str] = {
    "현재 v1.0": "Current v1.0",
    "제안 v1.1": "Proposal v1.1",
    "숙의 결과 기반 공간 룰 변경 후보": "Space rule change candidate based on deliberation results",
    "AI 룰 변경 제안": "AI rule change proposal",
    "반복된 리뷰를 바탕으로 공간 규칙 변경 후보를 생성했습니다.": "A space rule change candidate was created based on repeated reviews.",
    "반복된 리뷰를 바탕으로 공간 규칙 변경 후보를 생성했습니다": "A space rule change candidate was created based on repeated reviews.",
    "공간 룰 변경": "Space rule change",
    "공간 룰이 변경되었습니다.": "The space rules have been updated.",
    "적용된 룰 변경 로그": "Applied space rule change log",
    "정보 없음": "No information",
    "없음": "None",
    "상시": "Always",
    "매일": "Daily",
    "자유출입": "Free entry",
    "별도 안내": "Separate notice",
    "즉시 승인": "Instant approval",
    "숙의 필수": "Deliberation required",
    "장기 예약 할인": "Long-term reservation discount",
    "커뮤니티 기여 멤버 할인": "Community contributor member discount",
    "간단한 다과 허용": "Light snacks allowed",
    "음식 조리": "Cooking allowed",
    "반입 금지": "No outside food",
    "음주 금지": "No alcohol",
    "제한적 음주 허용": "Limited alcohol allowed",
    "음주 허용": "Alcohol allowed",
    "조용함": "Quiet",
    "보통": "Moderate",
    "큼": "Loud",
    "빔 프로젝터": "Beam projector",
    "무선 마이크": "Wireless microphone",
    "쓰레기 분리수거 및 배출": "Separate and dispose of trash",
    "가구 및 비품 원위치": "Return furniture and fixtures to their original positions",
}

RULE_CHANGE_FIELD_ALIASES: dict[str, str] = {
    "opening_hours": "operation_hours",
    "날짜/시간": "operation_hours",
    "시간": "operation_hours",
    "운영 시간": "operation_hours",
    "운영시간": "operation_hours",
    "정숙시간": "quiet_hours",
    "정숙 시간": "quiet_hours",
    "공간 최대 인원": "max_capacity",
    "공간 최대인원": "max_capacity",
    "공간 수용 인원": "max_capacity",
    "최대 수용 인원": "max_capacity",
    "최대 인원": "max_capacity",
    "최대 인원 수": "max_capacity",
    "최대인원": "max_capacity",
    "참가 인원": "max_capacity",
    "참가인원": "max_capacity",
    "참여 인원": "max_capacity",
    "참여인원": "max_capacity",
    "expected_participants": "max_capacity",
    "participants": "max_capacity",
    "이용 인원": "max_capacity",
    "이용인원": "max_capacity",
    "space_max_capacity": "max_capacity",
    "space_capacity": "max_capacity",
    "maximum_capacity": "max_capacity",
    "max_capacity": "max_capacity",
    "min_capacity": "min_capacity",
    "최소 인원": "min_capacity",
    "최소 수용 인원": "min_capacity",
    "소음 수준": "allowed_decibel",
    "소음 기준": "allowed_decibel",
    "noise_limit_db": "allowed_decibel",
    "noise_limit": "allowed_decibel",
    "음향 데시벨 준수": "allowed_decibel",
    "음향데시벨준수": "allowed_decibel",
    "noise_level": "noise_level",
    "장비 사용": "restricted_equipment",
    "장비 사용 제한": "restricted_equipment",
    "장비 제한": "restricted_equipment",
    "장비·설비 사용": "restricted_equipment",
    "음향 장비": "restricted_equipment",
    "음향장비": "restricted_equipment",
    "equipment_types": "equipment_types",
    "식음료": "food_policy",
    "식음료 규칙": "food_policy",
    "음식": "food_policy",
    "음식 규칙": "food_policy",
    "음주": "alcohol_policy",
    "음주 규칙": "alcohol_policy",
    "출입 방식": "entry_method",
    "별도 출입 공지": "entry_notice",
    "출입 공지": "entry_notice",
    "별도공지": "entry_notice",
    "승인 방식": "approval_method",
    "approval_type": "approval_method",
    "approval": "approval_method",
}

# 숙의에서 제시되는 시간 조정은 해당 이벤트의 일정 변경이다. APIND가 별도로
# 제안하는 공간 운영시간 변경과 달리, 로컬 숙의 결과를 공간의 영구 룰로 저장하면
# 이벤트 시간으로 공간 운영시간이 덮어써진다.
LOCAL_DELIBERATION_EVENT_SCHEDULE_FIELDS = {
    "opening_hours",
    "operation_hours",
    "start_time",
    "end_time",
    "time_slots",
    "activity_date",
    "activity_end_date",
    "date",
    "time",
    "schedule",
    "날짜/시간",
    "날짜",
    "시간",
    "일시",
    "일정",
    "이용시간",
    "운영시간",
    "운영 시간",
}
LOCAL_DELIBERATION_SOURCES = {"LIGHT_DELIBERATION", "GENERAL_DELIBERATION"}

RULE_CHANGE_APPLICABLE_KEYS = set(RULE_CHANGE_FIELD_LABELS.keys()) - {
    # 이벤트 신청값에 가까운 필드는 비교 표시는 하되 공간 룰에 새 키로 저장하지 않는다.
    "equipment_types",
    "noise_level",
}


def _space_owner_user_id(space: Space) -> int | None:
    raw = str(space.owner_id or "").strip()
    if raw.startswith("u_"):
        raw = raw[2:]
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _require_space_owner(space: Space, user_data: dict) -> None:
    if _space_owner_user_id(space) != int(user_data["user_id"]):
        raise HTTPException(
            status_code=403,
            detail={"code": "SPACE_RULE_CHANGE_FORBIDDEN", "content": "공간 등록자만 룰 변경 제안을 결정할 수 있습니다."},
        )


async def _require_space_owner_did_verified(space: Space, user_data: dict) -> None:
    owner_user_id = int(user_data["user_id"])
    verification = await verify_space_ownership_proof(space.id, owner_user_id)
    if verification.get("code") == "OWNERSHIP_PROOF_NOT_ISSUED":
        # 과거 Authledger 장애로 발급에 실패한 공간은 성공 이력이 없다는 이유만으로
        # 영구적으로 관리자 권한이 막히지 않도록, 현재 자격으로 한 번 복구 후 재검증한다.
        logger.info(
            "Retrying missing space ownership proof before owner authorization: space_id=%s owner_user_id=%s",
            space.id,
            owner_user_id,
        )
        await issue_space_ownership_proof(space.id, force_reissue=True)
        verification = await verify_space_ownership_proof(space.id, owner_user_id)
    if verification.get("success") is not True:
        if config.DID_ALLOW_OWNERSHIP_PROOF_BYPASS_ON_DEV:
            logger.warning(
                "DID ownership proof verification bypassed in dev: space_id=%s owner_user_id=%s verification=%s",
                space.id,
                owner_user_id,
                verification,
            )
            return
        raise HTTPException(
            status_code=403,
            detail={
                "code": "DID_OWNERSHIP_PROOF_VERIFICATION_FAILED",
                "content": "공간 소유증명 검증에 실패해 공간 관리자 권한을 행사할 수 없습니다.",
                "verification": verification,
            },
        )


def _normalize_rule_change_field_key(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return "unknown"
    if text in RULE_CHANGE_FIELD_ALIASES:
        return RULE_CHANGE_FIELD_ALIASES[text]
    snake = re.sub(r"[^0-9A-Za-z가-힣]+", "_", text).strip("_")
    if snake in RULE_CHANGE_FIELD_ALIASES:
        return RULE_CHANGE_FIELD_ALIASES[snake]
    return snake or "unknown"


def _is_local_deliberation_event_schedule_adjustment(raw_field: Any, source: str) -> bool:
    """Return whether a local deliberation item changes only an event schedule.

    APIND_CURRENT proposals are space-level proposals and may legitimately change
    operation_hours. Local deliberation options reuse similar labels for the
    requested event window, so their schedule values must never be persisted as
    a space rule.
    """
    if source not in LOCAL_DELIBERATION_SOURCES:
        return False
    text = str(raw_field or "").strip()
    if not text:
        return False
    snake = re.sub(r"[^0-9A-Za-z가-힣]+", "_", text.lower()).strip("_")
    return text in LOCAL_DELIBERATION_EVENT_SCHEDULE_FIELDS or snake in LOCAL_DELIBERATION_EVENT_SCHEDULE_FIELDS


def _rule_change_label(field_key: str, raw_label: Any = None, locale: str | None = None) -> str:
    if normalize_locale(locale) == "en" and field_key in RULE_CHANGE_FIELD_LABELS_EN:
        return RULE_CHANGE_FIELD_LABELS_EN[field_key]
    if field_key in RULE_CHANGE_FIELD_LABELS:
        return RULE_CHANGE_FIELD_LABELS[field_key]
    return str(raw_label or field_key or "변경 항목")


def _rule_value_to_text(value: Any, locale: str | None = None) -> str:
    value = normalize_rule_display_values(value, map_plain_list=True)
    if value is None:
        return "No information" if normalize_locale(locale) == "en" else "정보 없음"
    if isinstance(value, list):
        text = ", ".join(str(item) for item in value if item is not None) or "정보 없음"
    elif isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    else:
        text = str(value)
    if normalize_locale(locale) != "en":
        return text
    if text in RULE_CHANGE_VALUE_EN_TEXT:
        return RULE_CHANGE_VALUE_EN_TEXT[text]
    parts = [part.strip() for part in text.split(",")]
    if len(parts) > 1:
        return ", ".join(RULE_CHANGE_VALUE_EN_TEXT.get(part, part) for part in parts)
    translated = text
    for ko, en in sorted(RULE_CHANGE_VALUE_EN_TEXT.items(), key=lambda item: len(item[0]), reverse=True):
        translated = translated.replace(ko, en)
    return translated


def _localize_rule_change_item(item: SpaceRuleChangeComparisonItem, locale: str | None = None) -> SpaceRuleChangeComparisonItem:
    payload = item.model_dump()
    payload["label"] = _rule_change_label(item.field_key, item.label, locale) if normalize_locale(locale) == "en" else item.label
    payload["current_value"] = _rule_value_to_text(item.current_value, locale) if item.current_value is not None else None
    payload["proposed_value"] = _rule_value_to_text(item.proposed_value, locale) if item.proposed_value is not None else None
    payload["reason"] = _rule_value_to_text(item.reason, locale) if item.reason is not None else None
    return SpaceRuleChangeComparisonItem(**payload)


def _coerce_rule_value(field_key: str, value: Any) -> Any:
    if field_key in {"max_capacity", "min_capacity", "allowed_decibel"}:
        if value is None:
            return value
        match = re.search(r"-?\d+", str(value))
        if match:
            try:
                return int(match.group(0))
            except ValueError:
                return value
    if field_key in {"restricted_equipment", "provided_equipment", "cleanup_items"}:
        if isinstance(value, list):
            return display_label_list(value, EQUIPMENT_LABELS)
        if isinstance(value, str):
            return display_label_list([item.strip() for item in re.split(r"[,/·]", value) if item.strip()], EQUIPMENT_LABELS)
    return value


def _rule_change_reason(item: dict[str, Any]) -> str | None:
    reason = item.get("reason") or item.get("description") or item.get("attributed_to")
    return str(reason) if reason else None


def _rule_change_value(item: dict[str, Any]) -> Any:
    if "proposed_value" in item:
        return item.get("proposed_value")
    for key in ("adjusted", "value", "proposed", "new_value"):
        value = item.get(key)
        if value is not None and not (isinstance(value, str) and not value.strip()):
            return value
    return None


def _rule_change_current_value(
    item: dict[str, Any],
    *,
    field_key: str,
    current_admin_rules: dict[str, Any],
    source: str,
) -> Any:
    if source == "GENERAL_DELIBERATION":
        current_rule_value = current_admin_rules.get(field_key)
        if current_rule_value is not None:
            return current_rule_value
    if "current_value" in item:
        return item.get("current_value")
    return item.get("original", current_admin_rules.get(field_key))


def _append_restricted_equipment(current_value: Any, equipment: str) -> list[str]:
    if isinstance(current_value, list):
        values = [str(item).strip() for item in current_value if str(item).strip()]
    elif isinstance(current_value, str):
        values = [item.strip() for item in re.split(r"[,/·]", current_value) if item.strip()]
    else:
        values = []
    labels = display_label_list(values, EQUIPMENT_LABELS) if values else []
    if equipment not in labels:
        labels.append(equipment)
    return labels


def _equipment_rule_change_items(
    item: dict[str, Any],
    *,
    raw_field: Any,
    proposed_value: Any,
    current_admin_rules: dict[str, Any],
    source: str,
) -> list[SpaceRuleChangeComparisonItem]:
    if source != "GENERAL_DELIBERATION":
        return []
    raw_text = str(raw_field or "")
    proposed_text = _rule_value_to_text(proposed_value)
    searchable = f"{raw_text} {proposed_text}"
    if not any(token in searchable for token in ("음향", "장비", "데시벨", "dB", "db", "확성기")):
        return []

    reason = _rule_change_reason(item)
    items: list[SpaceRuleChangeComparisonItem] = []
    decibel_match = re.search(r"(\d{2,3})\s*(?:dB|db|데시벨)", proposed_text)
    if decibel_match:
        items.append(
            SpaceRuleChangeComparisonItem(
                field_key="allowed_decibel",
                label=_rule_change_label("allowed_decibel"),
                current_value=current_admin_rules.get("allowed_decibel"),
                proposed_value=int(decibel_match.group(1)),
                reason=reason,
                source=source,
                applicable=True,
            )
        )

    if "확성기" in searchable and re.search(r"(금지|미사용|사용\s*금지|제한)", searchable):
        current_restricted = current_admin_rules.get("restricted_equipment")
        items.append(
            SpaceRuleChangeComparisonItem(
                field_key="restricted_equipment",
                label=_rule_change_label("restricted_equipment"),
                current_value=current_restricted,
                proposed_value=_append_restricted_equipment(current_restricted, "확성기"),
                reason=reason,
                source=source,
                applicable=True,
            )
        )
    return items


def _comparison_item_from_adjustment(
    item: dict[str, Any],
    *,
    current_admin_rules: dict[str, Any],
    source: str,
) -> SpaceRuleChangeComparisonItem | None:
    if not isinstance(item, dict):
        return None

    raw_field = item.get("field_key") or item.get("field") or item.get("key") or item.get("label") or item.get("title")
    field_key = _normalize_rule_change_field_key(raw_field)
    if field_key == "unknown":
        return None

    proposed_value = _rule_change_value(item)
    if proposed_value is None or (isinstance(proposed_value, str) and not proposed_value.strip()):
        return None

    current_value = _rule_change_current_value(
        item,
        field_key=field_key,
        current_admin_rules=current_admin_rules,
        source=source,
    )
    reason = _rule_change_reason(item)
    return SpaceRuleChangeComparisonItem(
        field_key=field_key,
        label=_rule_change_label(field_key, raw_field),
        current_value=current_value if current_value is not None else current_admin_rules.get(field_key),
        proposed_value=proposed_value,
        reason=reason,
        source=source,
        applicable=field_key in RULE_CHANGE_APPLICABLE_KEYS,
    )


def _comparison_items_from_adjustment(
    item: dict[str, Any],
    *,
    current_admin_rules: dict[str, Any],
    source: str,
) -> list[SpaceRuleChangeComparisonItem]:
    if not isinstance(item, dict):
        return []
    raw_field = item.get("field_key") or item.get("field") or item.get("key") or item.get("label") or item.get("title")
    proposed_value = _rule_change_value(item)
    if proposed_value is None or (isinstance(proposed_value, str) and not proposed_value.strip()):
        return []
    if _is_local_deliberation_event_schedule_adjustment(raw_field, source):
        logger.info(
            "Ignoring local deliberation event schedule in space rule proposal: source=%s field=%s",
            source,
            raw_field,
        )
        return []

    equipment_items = _equipment_rule_change_items(
        item,
        raw_field=raw_field,
        proposed_value=proposed_value,
        current_admin_rules=current_admin_rules,
        source=source,
    )
    if equipment_items:
        return equipment_items

    comparison_item = _comparison_item_from_adjustment(item, current_admin_rules=current_admin_rules, source=source)
    return [comparison_item] if comparison_item else []


def _dedupe_comparison_items(items: list[SpaceRuleChangeComparisonItem]) -> list[SpaceRuleChangeComparisonItem]:
    result: list[SpaceRuleChangeComparisonItem] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        signature = (item.field_key, _rule_value_to_text(item.proposed_value))
        if signature in seen:
            continue
        seen.add(signature)
        result.append(item)
    return result


def _extract_rule_change_comparison(
    deliberation: EventDeliberation,
    current_admin_rules: dict[str, Any],
) -> tuple[str, list[SpaceRuleChangeComparisonItem]]:
    approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
    items: list[SpaceRuleChangeComparisonItem] = []

    light = approval_context.get("light_adjustment") if isinstance(approval_context.get("light_adjustment"), dict) else {}
    owner_review = light.get("owner_review") if isinstance(light.get("owner_review"), dict) else {}
    if owner_review.get("decision") == "approve" or deliberation.status == "COMPLETED":
        applied_policy = light.get("applied_policy") if isinstance(light.get("applied_policy"), dict) else {}
        raw_adjustments = applied_policy.get("approved_adjustments")
        if not isinstance(raw_adjustments, list):
            proposer_submission = light.get("proposer_submission") if isinstance(light.get("proposer_submission"), dict) else {}
            raw_adjustments = proposer_submission.get("proposed_adjustments")
        if isinstance(raw_adjustments, list):
            for raw in raw_adjustments:
                items.extend(
                    _comparison_items_from_adjustment(raw, current_admin_rules=current_admin_rules, source="LIGHT_DELIBERATION")
                )

    deliberate_wrap = approval_context.get("api_and_d_deliberate") if isinstance(approval_context.get("api_and_d_deliberate"), dict) else {}
    deliberate_body = deliberate_wrap.get("response_body") if isinstance(deliberate_wrap.get("response_body"), dict) else {}
    selected_option = approval_context.get("selected_option") if isinstance(approval_context.get("selected_option"), dict) else {}
    selected_value = str(selected_option.get("option") or "").strip().lower()
    if selected_value in {"b", "option_b", "option b"}:
        selected_option_key = "option_b"
    else:
        selected_option_key = "option_a"
    selected_option_body = deliberate_body.get(selected_option_key) if isinstance(deliberate_body.get(selected_option_key), dict) else {}
    raw_adjustments = selected_option_body.get("adjustments") if isinstance(selected_option_body.get("adjustments"), list) else []
    for raw in raw_adjustments:
        items.extend(
            _comparison_items_from_adjustment(raw, current_admin_rules=current_admin_rules, source="GENERAL_DELIBERATION")
        )

    source = "LIGHT_DELIBERATION" if any(item.source == "LIGHT_DELIBERATION" for item in items) else "GENERAL_DELIBERATION"
    return source, _dedupe_comparison_items(items)


def _rule_change_context(deliberation: EventDeliberation) -> dict[str, Any]:
    approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
    return approval_context.get("space_rule_change") if isinstance(approval_context.get("space_rule_change"), dict) else {}


def _proposal_status(deliberation: EventDeliberation) -> str:
    context = _rule_change_context(deliberation)
    decision = str(context.get("decision") or "").upper()
    if decision == "APPLY":
        return "applied"
    if decision == "KEEP":
        return "kept"
    if decision == "REWORK_REQUESTED":
        return "rework_requested"
    return "pending"


def _rule_change_detail_endpoint(space_id: int, proposal: SpaceRuleChangeProposalSummary) -> str:
    if proposal.status == "applied":
        return f"/api/spaces/{space_id}/rule-change/logs/{proposal.proposal_id}"
    return f"/api/spaces/{space_id}/rule-change/proposals/{proposal.proposal_id}"


def _proposal_summary_from_deliberation(
    deliberation: EventDeliberation,
    comparison: list[SpaceRuleChangeComparisonItem],
    source: str,
    current_revision: dict[str, Any],
    locale: str | None = None,
) -> SpaceRuleChangeProposalSummary:
    event = deliberation.event
    context = _rule_change_context(deliberation)
    response_locale = normalize_locale(locale)
    changed_fields = [_rule_change_label(item.field_key, item.label, response_locale) for item in comparison]
    warning_count = sum(1 for item in comparison if item.source == "GENERAL_DELIBERATION")
    consensus_count = sum(1 for item in comparison if item.source == "LIGHT_DELIBERATION")
    event_title = event.title if event else f"이벤트 {deliberation.event_id}"
    summary = " / ".join(changed_fields) if changed_fields else _rule_value_to_text("숙의 결과 기반 공간 룰 변경 후보", response_locale)
    title = f"{event_title} rule change proposal" if response_locale == "en" else f"{event_title} 룰 변경 제안"
    proposed_revision = _proposed_rule_revision(current_revision, RULE_CHANGE_TYPE_LIGHT_DELIBERATION)
    decided_at = None
    raw_decided_at = context.get("decided_at")
    if isinstance(raw_decided_at, str):
        try:
            decided_at = datetime.fromisoformat(raw_decided_at.replace("Z", "+00:00"))
        except Exception:
            decided_at = None
    return SpaceRuleChangeProposalSummary(
        proposal_id=f"deliberation-{deliberation.id}",
        deliberation_id=deliberation.id,
        event_id=deliberation.event_id,
        event_title=event_title,
        status=_proposal_status(deliberation),
        source=source,
        title=title,
        summary=summary,
        impact_counts=SpaceRuleChangeImpactCounts(
            trust_signal_count=len(comparison),
            consensus_count=consensus_count,
            warning_count=warning_count,
        ),
        current_rule_version=_rule_revision_display_label(current_revision["version"], proposal=False, locale=response_locale),
        proposed_rule_version=_rule_revision_display_label(proposed_revision["version"], proposal=True, locale=response_locale),
        current_rule_revision=SpaceRuleRevision(**current_revision),
        proposed_rule_revision=SpaceRuleRevision(**proposed_revision),
        changed_fields=changed_fields,
        created_at=deliberation.completed_at or deliberation.updated_at or deliberation.created_at,
        decided_at=decided_at,
    )


def _build_rule_change_detail(
    *,
    space: Space,
    rule_set: SpaceRuleSet,
    deliberation: EventDeliberation,
    current_revision: dict[str, Any],
    can_apply: bool,
    locale: str | None = None,
) -> SpaceRuleChangeProposalDetailResponse | None:
    response_locale = normalize_locale(locale)
    admin_rules = rule_set.admin_rules if isinstance(rule_set.admin_rules, dict) else {}
    source, comparison = _extract_rule_change_comparison(deliberation, admin_rules)
    if not comparison:
        return None
    localized_comparison = [_localize_rule_change_item(item, response_locale) for item in comparison]
    proposal = _proposal_summary_from_deliberation(deliberation, localized_comparison, source, current_revision, response_locale)
    proposed_revision = _proposed_rule_revision(current_revision, RULE_CHANGE_TYPE_LIGHT_DELIBERATION)
    proposed_admin_rules = dict(admin_rules)
    for item in comparison:
        if item.applicable:
            proposed_admin_rules[item.field_key] = _coerce_rule_value(item.field_key, item.proposed_value)
    return SpaceRuleChangeProposalDetailResponse(
        proposal=proposal,
        current_version={
            "version_label": _rule_revision_display_label(current_revision["version"], proposal=False, locale=response_locale),
            "revision": current_revision,
            "admin_rules": admin_rules,
            "summary": [_rule_value_to_text(admin_rules.get(item.field_key), response_locale) for item in comparison],
        },
        proposed_version={
            "version_label": _rule_revision_display_label(proposed_revision["version"], proposal=True, locale=response_locale),
            "revision": proposed_revision,
            "admin_rules": proposed_admin_rules,
            "summary": [_rule_value_to_text(item.proposed_value, response_locale) for item in comparison],
        },
        comparison=localized_comparison,
        can_apply=False,
    )


def _apind_proposal_status(proposal: ApindRuleChangeProposal) -> str:
    status = str(proposal.decision_status or "").strip().lower()
    if status in {"applied", "kept", "rework_requested", "withdrawn"}:
        return status
    return "pending"


def _apind_created_at(proposal: ApindRuleChangeProposal) -> datetime | None:
    raw = proposal.raw_response if isinstance(proposal.raw_response, dict) else {}
    created_at = raw.get("created_at")
    if isinstance(created_at, str):
        try:
            parsed = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=None)
        except Exception:
            return proposal.created_at
    return proposal.created_at


def _impact_counts_from_apind(proposal: ApindRuleChangeProposal) -> SpaceRuleChangeImpactCounts:
    evidence = proposal.evidence_summary if isinstance(proposal.evidence_summary, dict) else {}
    signal_count = evidence.get("signal_count")
    flow_counts = evidence.get("approval_flow_counts") if isinstance(evidence.get("approval_flow_counts"), dict) else {}
    feedback_patterns = evidence.get("feedback_patterns") if isinstance(evidence.get("feedback_patterns"), list) else []
    try:
        trust_signal_count = int(signal_count)
    except (TypeError, ValueError):
        trust_signal_count = len(proposal.proposed_changes or [])
    consensus_count = sum(int(value or 0) for value in flow_counts.values()) if flow_counts else len(proposal.proposed_changes or [])
    warning_count = len(feedback_patterns)
    return SpaceRuleChangeImpactCounts(
        trust_signal_count=trust_signal_count,
        consensus_count=consensus_count,
        warning_count=warning_count,
    )


def _localized_apind_proposal_content(
    proposal: ApindRuleChangeProposal,
    locale: str | None = None,
) -> tuple[str | None, list[dict[str, Any]]]:
    """Use APIND's parallel English payload when the client requests English."""
    raw_response = proposal.raw_response if isinstance(proposal.raw_response, dict) else {}
    summary: Any = proposal.summary
    proposed_changes: Any = proposal.proposed_changes

    if normalize_locale(locale) == "en":
        if isinstance(raw_response.get("summary_en"), str) and raw_response["summary_en"].strip():
            summary = raw_response["summary_en"]
        if isinstance(raw_response.get("proposed_changes_en"), list):
            proposed_changes = raw_response["proposed_changes_en"]

    return (
        str(summary).strip() if summary is not None and str(summary).strip() else None,
        [item for item in proposed_changes if isinstance(item, dict)] if isinstance(proposed_changes, list) else [],
    )


def _build_apind_rule_change_detail(
    *,
    space: Space,
    rule_set: SpaceRuleSet,
    proposal: ApindRuleChangeProposal,
    current_revision: dict[str, Any],
    can_apply: bool,
    locale: str | None = None,
) -> SpaceRuleChangeProposalDetailResponse | None:
    response_locale = normalize_locale(locale)
    admin_rules = rule_set.admin_rules if isinstance(rule_set.admin_rules, dict) else {}
    summary_text, raw_changes = _localized_apind_proposal_content(proposal, response_locale)
    comparison = _dedupe_comparison_items(
        [
            item
            for raw in raw_changes
            if (item := _comparison_item_from_adjustment(raw, current_admin_rules=admin_rules, source="APIND_CURRENT")) is not None
        ]
    )
    if not comparison:
        return None

    localized_comparison = [_localize_rule_change_item(item, response_locale) for item in comparison]
    changed_fields = [_rule_change_label(item.field_key, item.label, response_locale) for item in comparison]
    title = _rule_value_to_text(summary_text or "AI 룰 변경 제안", response_locale)
    proposed_admin_rules = dict(admin_rules)
    for item in comparison:
        if item.applicable:
            proposed_admin_rules[item.field_key] = _coerce_rule_value(item.field_key, item.proposed_value)

    summary = " / ".join(changed_fields) if changed_fields else title
    proposed_revision = _proposed_rule_revision(current_revision, RULE_CHANGE_TYPE_SYSTEM_REVIEW)
    summary_model = SpaceRuleChangeProposalSummary(
        proposal_id=proposal.dml_proposal_id,
        deliberation_id=None,
        event_id=None,
        event_title=title,
        status=_apind_proposal_status(proposal),
        source="APIND_CURRENT",
        title=title,
        summary=summary,
        impact_counts=_impact_counts_from_apind(proposal),
        current_rule_version=_rule_revision_display_label(current_revision["version"], proposal=False, locale=response_locale),
        proposed_rule_version=_rule_revision_display_label(proposed_revision["version"], proposal=True, locale=response_locale),
        current_rule_revision=SpaceRuleRevision(**current_revision),
        proposed_rule_revision=SpaceRuleRevision(**proposed_revision),
        changed_fields=changed_fields,
        created_at=_apind_created_at(proposal),
        decided_at=proposal.decided_at,
    )
    return SpaceRuleChangeProposalDetailResponse(
        proposal=summary_model,
        current_version={
            "version_label": _rule_revision_display_label(current_revision["version"], proposal=False, locale=response_locale),
            "revision": current_revision,
            "admin_rules": admin_rules,
            "summary": [_rule_value_to_text(admin_rules.get(item.field_key), response_locale) for item in comparison],
        },
        proposed_version={
            "version_label": _rule_revision_display_label(proposed_revision["version"], proposal=True, locale=response_locale),
            "revision": proposed_revision,
            "admin_rules": proposed_admin_rules,
            "summary": [_rule_value_to_text(item.proposed_value, response_locale) for item in comparison],
        },
        comparison=localized_comparison,
        can_apply=False,
    )


def _proposal_id_to_deliberation_id(proposal_id: str) -> int:
    match = re.fullmatch(r"deliberation-(\d+)", proposal_id.strip())
    if not match:
        raise HTTPException(status_code=404, detail={"code": "SPACE_RULE_CHANGE_PROPOSAL_NOT_FOUND", "content": "룰 변경 제안을 찾을 수 없습니다."})
    return int(match.group(1))


def _is_apind_proposal_id(proposal_id: str) -> bool:
    return proposal_id.strip().startswith("apind-")


def _rule_change_sort_datetime(value: datetime | None) -> datetime:
    if value is None:
        return datetime.min
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


async def _refresh_rule_change_current_for_space_safely(session: AsyncSession, space: Space) -> None:
    try:
        async with session.begin_nested():
            await fetch_and_store_current_for_space(session, space)
        await session.commit()
    except Exception as exc:
        logger.warning(
            "APIND current rule-change refresh skipped: space_id=%s error=%s",
            getattr(space, "id", None),
            exc,
            exc_info=True,
        )


async def _refresh_rule_change_current_for_spaces_safely(session: AsyncSession, spaces: list[Space]) -> None:
    try:
        async with session.begin_nested():
            await fetch_and_store_current_for_spaces(session, spaces)
        await session.commit()
    except Exception as exc:
        logger.warning("APIND bulk current rule-change refresh skipped: error=%s", exc, exc_info=True)


async def _load_space_and_rule_set(session: AsyncSession, space_id: int) -> tuple[Space, SpaceRuleSet]:
    stmt = (
        select(Space)
        .where(Space.id == space_id, Space.deleted_at.is_(None))
        .options(selectinload(Space.space_rule_sets))
    )
    result = await session.execute(stmt)
    space = result.scalar_one_or_none()
    if space is None:
        rc = ResponseCodes.Space.NOT_FOUND
        raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})
    rule_sets = [rule for rule in (space.space_rule_sets or []) if rule.deleted_at is None]
    rule_set = next((rule for rule in rule_sets if rule.is_active), None) or (rule_sets[0] if rule_sets else None)
    if rule_set is None:
        raise HTTPException(status_code=404, detail={"code": "SPACE_RULE_NOT_FOUND", "content": "공간 규칙을 찾을 수 없습니다."})
    return space, rule_set


async def _load_rule_change_deliberations(session: AsyncSession, space_id: int) -> list[EventDeliberation]:
    stmt = (
        select(EventDeliberation)
        .where(
            EventDeliberation.space_id == space_id,
            EventDeliberation.deleted_at.is_(None),
            EventDeliberation.status.in_(["COMPLETED", "IN_REVIEW", "REQUESTED", "REWORK_REQUIRED"]),
        )
        .options(selectinload(EventDeliberation.event))
        .order_by(EventDeliberation.updated_at.desc(), EventDeliberation.id.desc())
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def _load_apind_rule_change_proposals(session: AsyncSession, space_id: int) -> list[ApindRuleChangeProposal]:
    stmt = (
        select(ApindRuleChangeProposal)
        .where(
            ApindRuleChangeProposal.space_id == space_id,
            ApindRuleChangeProposal.deleted_at.is_(None),
        )
        .order_by(ApindRuleChangeProposal.created_at.desc(), ApindRuleChangeProposal.id.desc())
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def _load_apind_rule_change_proposal(
    session: AsyncSession,
    *,
    space_id: int,
    proposal_id: str,
) -> ApindRuleChangeProposal:
    stmt = select(ApindRuleChangeProposal).where(
        ApindRuleChangeProposal.space_id == space_id,
        ApindRuleChangeProposal.dml_proposal_id == proposal_id,
        ApindRuleChangeProposal.deleted_at.is_(None),
    )
    proposal = (await session.execute(stmt)).scalar_one_or_none()
    if proposal is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "SPACE_RULE_CHANGE_PROPOSAL_NOT_FOUND", "content": "룰 변경 제안을 찾을 수 없습니다."},
        )
    return proposal


def _apply_rule_change_to_admin_rules(
    admin_rules: dict[str, Any],
    comparison: list[SpaceRuleChangeComparisonItem],
) -> dict[str, Any]:
    updated = dict(admin_rules)
    changed_fields: set[str] = set()
    for item in comparison:
        if item.applicable:
            updated[item.field_key] = _coerce_rule_value(item.field_key, item.proposed_value)
            changed_fields.add(item.field_key)
    _validate_rule_change_policy_limits(updated, changed_fields)
    _normalize_operation_period_payload(updated)
    return normalize_rule_display_values(updated)


def _validate_rule_change_policy_limits(updated_rules: dict[str, Any], changed_fields: set[str]) -> None:
    """Reject APIND proposals outside the approved review-trigger policy bounds."""
    if "allowed_decibel" in changed_fields:
        value = updated_rules.get("allowed_decibel")
        if not isinstance(value, int) or not 30 <= value <= 150:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "RULE_CHANGE_DECIBEL_OUT_OF_RANGE",
                    "content": "소음 기준은 30dB 이상 150dB 이하로만 변경할 수 있습니다.",
                },
            )

    if "max_capacity" in changed_fields:
        value = updated_rules.get("max_capacity")
        if not isinstance(value, int) or not 1 <= value <= 100:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "RULE_CHANGE_CAPACITY_OUT_OF_RANGE",
                    "content": "최대 수용 인원은 1명 이상 100명 이하로만 변경할 수 있습니다.",
                },
            )
        min_capacity = updated_rules.get("min_capacity")
        if isinstance(min_capacity, int) and value < min_capacity:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "RULE_CHANGE_CAPACITY_BELOW_MINIMUM",
                    "content": "최대 수용 인원은 최소 수용 인원보다 작게 변경할 수 없습니다.",
                },
            )


def _rule_change_log_item(
    history: SpaceRuleSetHistory,
    space_id: int,
    locale: str | None = None,
) -> SpaceRuleChangeLogItem:
    after = history.after if isinstance(history.after, dict) else {}
    before = history.before if isinstance(history.before, dict) else {}
    meta = after.get("space_rule_change") if isinstance(after.get("space_rule_change"), dict) else {}
    changed_admin_rules = after.get("admin_rules") if isinstance(after.get("admin_rules"), dict) else {}
    before_admin_rules = before.get("admin_rules") if isinstance(before.get("admin_rules"), dict) else {}
    raw_changed_fields = meta.get("changed_fields") if isinstance(meta.get("changed_fields"), list) else []
    changed_field_keys = [
        _normalize_rule_change_field_key(value)
        for value in raw_changed_fields
        if _normalize_rule_change_field_key(value) != "unknown"
    ]
    if not changed_field_keys:
        changed_field_keys = [
            key
            for key in changed_admin_rules.keys() | before_admin_rules.keys()
            if changed_admin_rules.get(key) != before_admin_rules.get(key)
        ]
    changed_fields = [_rule_change_label(key, locale=locale) for key in dict.fromkeys(changed_field_keys)]
    title = _rule_value_to_text(meta.get("title") or "공간 룰 변경", locale)
    summary = " / ".join(changed_fields) if changed_fields else _rule_value_to_text(
        meta.get("summary") or "공간 룰이 변경되었습니다.",
        locale,
    )
    return SpaceRuleChangeLogItem(
        log_id=history.id,
        space_id=space_id,
        space_rule_set_id=history.space_rule_set_id,
        title=title,
        summary=summary,
        changed_fields=changed_fields,
        source_event_id=meta.get("event_id") if isinstance(meta.get("event_id"), int) else None,
        source_deliberation_id=meta.get("deliberation_id") if isinstance(meta.get("deliberation_id"), int) else None,
        decision=meta.get("decision") if isinstance(meta.get("decision"), str) else None,
        revision=SpaceRuleRevision(**_rule_revision_payload(history)) if history.change_type in RULE_CHANGE_TYPES else None,
        created_at=history.created_at,
    )


def _rule_change_log_ref_matches(history: SpaceRuleSetHistory, log_ref: str) -> bool:
    after = history.after if isinstance(history.after, dict) else {}
    meta = after.get("space_rule_change") if isinstance(after.get("space_rule_change"), dict) else {}
    if not meta:
        return False

    ref = log_ref.strip()
    for key in ("proposal_id", "dml_proposal_id", "apind_proposal_id"):
        if str(meta.get(key) or "") == ref:
            return True

    deliberation_id = meta.get("deliberation_id")
    if isinstance(deliberation_id, int) and ref == f"deliberation-{deliberation_id}":
        return True

    return False


async def _load_rule_change_log_history(session: AsyncSession, space_id: int, log_ref: str) -> SpaceRuleSetHistory:
    filters = [
        SpaceRuleSet.space_id == space_id,
        SpaceRuleSet.deleted_at.is_(None),
        SpaceRuleSetHistory.deleted_at.is_(None),
    ]
    ref = log_ref.strip()
    if ref.isdigit():
        filters.append(SpaceRuleSetHistory.id == int(ref))

    stmt = (
        select(SpaceRuleSetHistory)
        .join(SpaceRuleSet, SpaceRuleSet.id == SpaceRuleSetHistory.space_rule_set_id)
        .where(*filters)
        .order_by(SpaceRuleSetHistory.created_at.desc(), SpaceRuleSetHistory.id.desc())
    )
    result = await session.execute(stmt)
    histories = result.scalars().all()
    if ref.isdigit() and histories:
        return histories[0]
    for history in histories:
        if _rule_change_log_ref_matches(history, ref):
            return history
    raise HTTPException(status_code=404, detail={"code": "SPACE_RULE_CHANGE_LOG_NOT_FOUND", "content": "룰 변경 로그를 찾을 수 없습니다."})


@router.get(
    "/{id}/rules",
    response_model=SpaceRuleSetResponse,
    openapi_extra={"summary": "공간 규칙 조회", "x-summary-kr": "공간 규칙 조회"},
)
async def get_space_rules(
    id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
    user_data: dict | None = Depends(get_user_from_token_optional),
):
    """공간 `id`에 연결된 규칙 1건을 조회합니다. draft 공간은 본인만, completed 공간은 로그인 없이도 조회할 수 있습니다."""
    try:
        async for session in get_async_db():
            stmt_space = select(Space).where(Space.id == id, Space.deleted_at.is_(None), space_readable((user_data or {}).get("user_id")))
            r_space = await session.execute(stmt_space)
            space = r_space.scalar_one_or_none()
            if not space:
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

            is_owner = user_data and space.owner_id == f"u_{user_data['user_id']}"
            if space.status in SPACE_STATUS_PRIVATE and not is_owner:
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

            stmt = select(SpaceRuleSet).where(
                SpaceRuleSet.space_id == id,
                SpaceRuleSet.deleted_at.is_(None),
            ).order_by(
                SpaceRuleSet.is_active.desc(),
                SpaceRuleSet.updated_at.desc().nulls_last(),
                SpaceRuleSet.created_at.desc().nulls_last(),
                SpaceRuleSet.id.desc(),
            ).limit(1)
            result = await session.execute(stmt)
            rule_set = result.scalar_one_or_none()
            if not rule_set:
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})
            return _rule_set_response(rule_set, locale=normalize_locale(locale or accept_language))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 규칙 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/{id}/rules/history",
    response_model=SpaceRuleSetHistoryListResponse,
    description=(
        "공간 규칙의 감사 이력과 누적 버전 이력을 최신순으로 조회합니다. "
        "version/change_type/parent_revision_id가 있는 행은 정책 적용 후 생성된 규칙 버전이며, "
        "기존 감사 이력은 해당 값이 null입니다."
    ),
    openapi_extra={
        "summary": "공간 규칙 변경 이력 조회",
        "x-summary-kr": "공간 규칙 변경 이력 조회",
        "x-admin-only": True,
    },
)
async def get_space_rule_histories(
    id: int,
    db: AsyncSession = Depends(get_async_db),
    user_data: dict | None = Depends(get_user_from_token_optional),
):
    """공간 `id`에 연결된 규칙 변경 이력을 최신순으로 조회합니다. draft 공간은 본인만, completed 공간은 로그인 없이도 조회할 수 있습니다."""
    try:
        async for session in get_async_db():
            stmt_space = select(Space).where(Space.id == id, Space.deleted_at.is_(None), space_readable((user_data or {}).get("user_id")))
            r_space = await session.execute(stmt_space)
            space = r_space.scalar_one_or_none()
            if not space:
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

            is_owner = user_data and space.owner_id == f"u_{user_data['user_id']}"
            if space.status in SPACE_STATUS_PRIVATE and not is_owner:
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

            stmt = (
                select(SpaceRuleSetHistory)
                .join(SpaceRuleSet, SpaceRuleSet.id == SpaceRuleSetHistory.space_rule_set_id)
                .where(
                    SpaceRuleSet.space_id == id,
                    SpaceRuleSet.deleted_at.is_(None),
                    SpaceRuleSetHistory.deleted_at.is_(None),
                )
                .order_by(SpaceRuleSetHistory.created_at.desc(), SpaceRuleSetHistory.id.desc())
            )
            result = await session.execute(stmt)
            histories = result.scalars().all()
            items = [_rule_set_history_response(history) for history in histories]
            return SpaceRuleSetHistoryListResponse(items=items, total_count=len(items))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 규칙 이력 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/{id}/rule-change/proposals",
    response_model=SpaceRuleChangeProposalListResponse,
    description=(
        "[화면ID: RCA-01][화면명: 룰 변경 제안 목록] "
        "숙의 과정에서 승인/선택된 조정안을 기반으로 공간 룰 변경 후보를 조회합니다. "
        "응답의 current_rule_revision/proposed_rule_revision은 현재 누적 버전과 적용 시 예상 버전입니다. "
        "실제 버전은 APPLY 시점에 잠금 후 다시 계산됩니다."
    ),
    openapi_extra={"summary": "공간 룰 변경 제안 목록", "x-summary-kr": "공간 룰 변경 제안 목록", "x-screen-ids": ["RCA-01"]},
)
async def get_space_rule_change_proposals(
    id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
    user_data: dict | None = Depends(get_user_from_token_optional),
):
    try:
        response_locale = normalize_locale(locale or accept_language)
        async for session in get_async_db():
            space, rule_set = await _load_space_and_rule_set(session, id)
            if space.status in SPACE_STATUS_PRIVATE and (not user_data or _space_owner_user_id(space) != int(user_data["user_id"])):
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

            can_apply = bool(user_data and _space_owner_user_id(space) == int(user_data["user_id"]))
            if not can_apply:
                operating_history.fail("OPERATING_OWNER_REQUIRED", "미결 규칙 변경 근거는 공간 제공자만 확인할 수 있습니다.", 403)
            current_revision = await _current_rule_revision(session, rule_set)
            items: list[SpaceRuleChangeProposalSummary] = []
            for deliberation in await _load_rule_change_deliberations(session, id):
                detail = _build_rule_change_detail(space=space, rule_set=rule_set, deliberation=deliberation, current_revision=current_revision, can_apply=can_apply, locale=response_locale)
                if detail:
                    items.append(detail.proposal)
            for apind_proposal in await _load_apind_rule_change_proposals(session, id):
                _, _, _, detail = await operating_history.get_apind_review(session, id, apind_proposal.apind_proposal_id, int(user_data["user_id"]))
                if detail:
                    items.append(detail.proposal)
            if can_apply:
                for candidate in await operating_history.refresh_proposals(session, space, rule_set):
                    items.append(operating_history.proposal_detail(candidate, rule_set, current_revision).proposal)
                await session.commit()
            items.sort(key=lambda item: _rule_change_sort_datetime(item.created_at), reverse=True)
            return SpaceRuleChangeProposalListResponse(space_id=id, items=items, total_count=len(items))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 룰 변경 제안 목록 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/{id}/rule-change/proposals/{proposal_id}",
    response_model=SpaceRuleChangeProposalDetailResponse,
    description=(
        "[화면ID: RCA-02,RCA-03][화면명: AI 룰 변경 제안/현재·제안 비교] "
        "공간 룰 변경 후보의 변경 근거와 현재·제안 누적 버전 비교 데이터를 조회합니다."
    ),
    openapi_extra={"summary": "공간 룰 변경 제안 상세", "x-summary-kr": "공간 룰 변경 제안 상세", "x-screen-ids": ["RCA-02", "RCA-03"]},
)
async def get_space_rule_change_proposal_detail(
    id: int,
    proposal_id: str,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
    user_data: dict | None = Depends(get_user_from_token_optional),
):
    if _is_apind_proposal_id(proposal_id):
        if user_data is None:
            operating_history.fail("AUTH_REQUIRED", "로그인이 필요합니다.", 401)
        _, _, _, detail = await operating_history.get_apind_review(db, id, proposal_id, int(user_data["user_id"]))
        await db.commit()
        return detail
    if proposal_id.startswith("operating-"):
        if user_data is None:
            operating_history.fail("AUTH_REQUIRED", "로그인이 필요합니다.", 401)
        _, _, _, detail = await operating_history.get_proposal_detail(db, id, proposal_id, int(user_data["user_id"]))
        await db.commit()
        return detail
    try:
        response_locale = normalize_locale(locale or accept_language)
        async for session in get_async_db():
            space, rule_set = await _load_space_and_rule_set(session, id)
            if space.status in SPACE_STATUS_PRIVATE and (not user_data or _space_owner_user_id(space) != int(user_data["user_id"])):
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})
            can_apply = bool(user_data and _space_owner_user_id(space) == int(user_data["user_id"]))
            if not can_apply:
                operating_history.fail("OPERATING_OWNER_REQUIRED", "미결 규칙 변경 근거는 공간 제공자만 확인할 수 있습니다.", 403)
            current_revision = await _current_rule_revision(session, rule_set)
            if _is_apind_proposal_id(proposal_id):
                apind_proposal = await _load_apind_rule_change_proposal(session, space_id=id, proposal_id=proposal_id)
                detail = _build_apind_rule_change_detail(space=space, rule_set=rule_set, proposal=apind_proposal, current_revision=current_revision, can_apply=can_apply, locale=response_locale)
                if detail is None:
                    raise HTTPException(
                        status_code=404,
                        detail={"code": "SPACE_RULE_CHANGE_PROPOSAL_NOT_FOUND", "content": "룰 변경 제안을 찾을 수 없습니다."},
                    )
                return detail
            deliberation_id = _proposal_id_to_deliberation_id(proposal_id)
            stmt = (
                select(EventDeliberation)
                .where(
                    EventDeliberation.id == deliberation_id,
                    EventDeliberation.space_id == id,
                    EventDeliberation.deleted_at.is_(None),
                )
                .options(selectinload(EventDeliberation.event))
            )
            result = await session.execute(stmt)
            deliberation = result.scalar_one_or_none()
            if deliberation is None:
                raise HTTPException(
                    status_code=404,
                    detail={"code": "SPACE_RULE_CHANGE_PROPOSAL_NOT_FOUND", "content": "룰 변경 제안을 찾을 수 없습니다."},
                )
            detail = _build_rule_change_detail(space=space, rule_set=rule_set, deliberation=deliberation, current_revision=current_revision, can_apply=can_apply, locale=response_locale)
            if detail is None:
                raise HTTPException(
                    status_code=404,
                    detail={"code": "SPACE_RULE_CHANGE_PROPOSAL_NOT_FOUND", "content": "룰 변경 제안을 찾을 수 없습니다."},
                )
            return detail
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 룰 변경 제안 상세 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.post(
    "/{id}/rule-change/proposals/{proposal_id}/decision",
    response_model=SpaceRuleChangeDecisionResponse,
    description=(
        "[화면ID: RCA-03,RCA-04][화면명: 룰 변경 결정/결과] "
        "공간 등록자가 룰 변경 후보를 적용(APPLY), 유지(KEEP), 재검토 요청(REWORK_REQUESTED)합니다. "
        "APPLY 시 active space_rule_set.admin_rules를 갱신하고 누적 규칙 버전을 확정합니다. "
        "숙의 제안은 minor, SLM 시스템 제안은 major를 증가시키며 applied_rule_revision으로 확정 버전을 반환합니다."
    ),
    openapi_extra={
        "summary": "공간 룰 변경 결정",
        "x-summary-kr": "공간 룰 변경 결정",
        "x-screen-ids": ["RCA-03", "RCA-04"],
        "x-owner-only": True,
    },
)
async def decide_space_rule_change_proposal(
    id: int,
    proposal_id: str,
    request: SpaceRuleChangeDecisionRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    if _is_apind_proposal_id(proposal_id):
        _, _, review, _ = await operating_history.get_apind_review(db, id, proposal_id, int(user_data["user_id"]))
        proposal_id = review.proposal_id
    if proposal_id.startswith("operating-"):
        space, _ = await operating_history.load_space(db, id)
        operating_history.owner(space, int(user_data["user_id"]))
        from app.models.operating_history import OperatingDecision
        prior = None
        if request.request_id:
            prior = (await db.execute(select(OperatingDecision.id).where(
                OperatingDecision.space_id == id, OperatingDecision.user_id == int(user_data["user_id"]),
                OperatingDecision.request_id == str(request.request_id)))).scalar_one_or_none()
        if prior is None:
            await _require_space_owner_did_verified(space, user_data)
        result = await operating_history.decide_proposal(db, id, proposal_id, int(user_data["user_id"]), request)
        await db.commit()
        return result
    if request.decision == "APPLY":
        operating_history.fail("OPERATING_EVIDENCE_REQUIRED", "기존 후보는 최신 운영 근거를 확인한 운영 사례 제안에서 적용해주세요.")
    try:
        async for session in get_async_db():
            space, rule_set = await _load_space_and_rule_set(session, id)
            _require_space_owner(space, user_data)
            await _require_space_owner_did_verified(space, user_data)
            current_revision = await _current_rule_revision(session, rule_set)
            if _is_apind_proposal_id(proposal_id):
                apind_proposal = await _load_apind_rule_change_proposal(session, space_id=id, proposal_id=proposal_id)
                detail = _build_apind_rule_change_detail(space=space, rule_set=rule_set, proposal=apind_proposal, current_revision=current_revision, can_apply=True)
                if detail is None:
                    raise HTTPException(
                        status_code=404,
                        detail={"code": "SPACE_RULE_CHANGE_PROPOSAL_NOT_FOUND", "content": "룰 변경 제안을 찾을 수 없습니다."},
                    )
                if detail.proposal.status != "pending":
                    raise HTTPException(
                        status_code=409,
                        detail={"code": "SPACE_RULE_CHANGE_ALREADY_DECIDED", "content": "이미 결정된 룰 변경 제안입니다."},
                    )

                now = datetime.utcnow()
                before_snapshot = _rule_set_snapshot(rule_set)
                history: SpaceRuleSetHistory | None = None

                if request.decision == "APPLY":
                    current_admin_rules = rule_set.admin_rules if isinstance(rule_set.admin_rules, dict) else {}
                    next_admin_rules = _apply_rule_change_to_admin_rules(current_admin_rules, detail.comparison)
                    _apply_operation_period_to_space(space, next_admin_rules)
                    _apply_operation_hours_to_space(space, next_admin_rules)
                    _apply_capacity_rules_to_space(space, next_admin_rules)
                    _apply_entry_notice_to_space(space, next_admin_rules)
                    rule_set.admin_rules = next_admin_rules
                    rule_set.status = "completed"
                    rule_set.is_active = True
                    space.status = "completed"

                    after_snapshot = _rule_set_snapshot(rule_set)
                    after_snapshot["space_rule_change"] = {
                        "decision": request.decision,
                        "source": "APIND_CURRENT",
                        "revision_change_type": RULE_CHANGE_TYPE_SYSTEM_REVIEW,
                        "apind_proposal_id": apind_proposal.apind_proposal_id,
                        "dml_proposal_id": apind_proposal.dml_proposal_id,
                        "title": detail.proposal.title,
                        "summary": detail.proposal.summary,
                        "changed_fields": detail.proposal.changed_fields,
                        "decided_at": now.isoformat(),
                        "decided_by": int(user_data["user_id"]),
                    }
                    history = await _record_versioned_rule_change(
                        session,
                        rule_set=rule_set,
                        change_type=RULE_CHANGE_TYPE_SYSTEM_REVIEW,
                        before_snapshot=before_snapshot,
                        after_snapshot=after_snapshot,
                        created_by_user_id=int(user_data["user_id"]),
                    )
                    await add_rule_change_workflow_log(
                        session,
                        workflow_step="SPACE_RULE_APPLIED",
                        status="SUCCESS",
                        space_id=space.id,
                        apind_space_id=str(space.space_id),
                        apind_proposal_id=apind_proposal.apind_proposal_id,
                        dml_proposal_id=apind_proposal.dml_proposal_id,
                        payload={"rule_set_id": rule_set.id, "history_id": history.id},
                        response={"changed_fields": detail.proposal.changed_fields},
                        created_by_user_id=int(user_data["user_id"]),
                    )

                apind_proposal.decision_status = APIND_DECISION_TO_DML_STATUS[request.decision]
                apind_proposal.decided_at = now
                apind_proposal.decided_by_user_id = int(user_data["user_id"])
                apind_proposal.decision_comment = request.comment
                apind_proposal.callback_status = "PENDING"
                await add_rule_change_workflow_log(
                    session,
                    workflow_step={
                        "APPLY": "DECISION_APPLIED",
                        "KEEP": "DECISION_KEPT",
                        "REWORK_REQUESTED": "REWORK_REQUESTED",
                    }[request.decision],
                    status="SUCCESS",
                    space_id=space.id,
                    apind_space_id=str(space.space_id),
                    apind_proposal_id=apind_proposal.apind_proposal_id,
                    dml_proposal_id=apind_proposal.dml_proposal_id,
                    payload={"decision": request.decision, "comment": request.comment},
                    response={"decision_status": apind_proposal.decision_status},
                    created_by_user_id=int(user_data["user_id"]),
                )
                await session.commit()

                if request.decision == "APPLY":
                    sync_result = await sync_space_to_apind(id, trigger="space_rule_change_apply")
                    logger.info("APind sync result after APIND current rule change apply: space_id=%s result=%s", id, sync_result)

                callback_ok = await send_decision_callback(session, apind_proposal, request.decision)
                await session.commit()
                if not callback_ok:
                    logger.warning(
                        "APIND rule-change decision callback will need retry: dml_proposal_id=%s apind_proposal_id=%s",
                        apind_proposal.dml_proposal_id,
                        apind_proposal.apind_proposal_id,
                    )

                if history is not None:
                    await session.refresh(history)
                updated_summary = detail.proposal.model_copy(update={"status": _apind_proposal_status(apind_proposal), "decided_at": now})
                message_map = {
                    "APPLY": "룰 변경을 적용했습니다.",
                    "KEEP": "기존 룰을 유지하기로 결정했습니다.",
                    "REWORK_REQUESTED": "룰 변경 제안을 재검토 요청했습니다.",
                }
                return SpaceRuleChangeDecisionResponse(
                    proposal=updated_summary,
                    applied_history_id=history.id if history else None,
                    applied_rule_set_id=rule_set.id if request.decision == "APPLY" else None,
                    applied_rule_revision=SpaceRuleRevision(**_rule_revision_payload(history)) if history else None,
                    message=message_map[request.decision],
                )

            deliberation_id = _proposal_id_to_deliberation_id(proposal_id)
            stmt = (
                select(EventDeliberation)
                .where(
                    EventDeliberation.id == deliberation_id,
                    EventDeliberation.space_id == id,
                    EventDeliberation.deleted_at.is_(None),
                )
                .options(selectinload(EventDeliberation.event))
            )
            result = await session.execute(stmt)
            deliberation = result.scalar_one_or_none()
            if deliberation is None:
                raise HTTPException(
                    status_code=404,
                    detail={"code": "SPACE_RULE_CHANGE_PROPOSAL_NOT_FOUND", "content": "룰 변경 제안을 찾을 수 없습니다."},
                )

            detail = _build_rule_change_detail(space=space, rule_set=rule_set, deliberation=deliberation, current_revision=current_revision, can_apply=True)
            if detail is None:
                raise HTTPException(
                    status_code=404,
                    detail={"code": "SPACE_RULE_CHANGE_PROPOSAL_NOT_FOUND", "content": "룰 변경 제안을 찾을 수 없습니다."},
                )
            if detail.proposal.status != "pending":
                raise HTTPException(
                    status_code=409,
                    detail={"code": "SPACE_RULE_CHANGE_ALREADY_DECIDED", "content": "이미 결정된 룰 변경 제안입니다."},
                )

            now = datetime.utcnow()
            approval_context = dict(deliberation.approval_context) if isinstance(deliberation.approval_context, dict) else {}
            rule_change_context = {
                "decision": request.decision,
                "comment": request.comment,
                "decided_at": now.isoformat(),
                "decided_by": int(user_data["user_id"]),
                "proposal_id": proposal_id,
            }
            before_snapshot = _rule_set_snapshot(rule_set)
            history: SpaceRuleSetHistory | None = None

            if request.decision == "APPLY":
                current_admin_rules = rule_set.admin_rules if isinstance(rule_set.admin_rules, dict) else {}
                next_admin_rules = _apply_rule_change_to_admin_rules(current_admin_rules, detail.comparison)
                _apply_operation_period_to_space(space, next_admin_rules)
                _apply_operation_hours_to_space(space, next_admin_rules)
                _apply_capacity_rules_to_space(space, next_admin_rules)
                _apply_entry_notice_to_space(space, next_admin_rules)
                rule_set.admin_rules = next_admin_rules
                rule_set.status = "completed"
                rule_set.is_active = True
                space.status = "completed"

                after_snapshot = _rule_set_snapshot(rule_set)
                after_snapshot["space_rule_change"] = {
                    "decision": request.decision,
                    "source": RULE_CHANGE_TYPE_LIGHT_DELIBERATION,
                    "event_id": deliberation.event_id,
                    "deliberation_id": deliberation.id,
                    "title": detail.proposal.title,
                    "summary": detail.proposal.summary,
                    "changed_fields": detail.proposal.changed_fields,
                    "decided_at": now.isoformat(),
                    "decided_by": int(user_data["user_id"]),
                }
                history = await _record_versioned_rule_change(
                    session,
                    rule_set=rule_set,
                    change_type=RULE_CHANGE_TYPE_LIGHT_DELIBERATION,
                    before_snapshot=before_snapshot,
                    after_snapshot=after_snapshot,
                    created_by_user_id=int(user_data["user_id"]),
                )
                rule_change_context["applied_rule_set_id"] = rule_set.id
                rule_change_context["applied_history_id"] = history.id
                await add_rule_change_workflow_log(
                    session,
                    workflow_step="SPACE_RULE_APPLIED",
                    status="SUCCESS",
                    space_id=space.id,
                    apind_space_id=str(space.space_id),
                    dml_event_id=deliberation.event_id,
                    event_id=str(deliberation.event_id),
                    dml_proposal_id=proposal_id,
                    payload={"rule_set_id": rule_set.id, "history_id": history.id},
                    response={"changed_fields": detail.proposal.changed_fields},
                    created_by_user_id=int(user_data["user_id"]),
                )

            approval_context["space_rule_change"] = rule_change_context
            deliberation.approval_context = approval_context
            flag_modified(deliberation, "approval_context")
            await add_rule_change_workflow_log(
                session,
                workflow_step={
                    "APPLY": "DECISION_APPLIED",
                    "KEEP": "DECISION_KEPT",
                    "REWORK_REQUESTED": "REWORK_REQUESTED",
                }[request.decision],
                status="SUCCESS",
                space_id=space.id,
                apind_space_id=str(space.space_id),
                dml_event_id=deliberation.event_id,
                event_id=str(deliberation.event_id),
                dml_proposal_id=proposal_id,
                payload={"decision": request.decision, "comment": request.comment},
                response={"deliberation_id": deliberation.id},
                created_by_user_id=int(user_data["user_id"]),
            )
            await session.commit()

            if request.decision == "APPLY":
                sync_result = await sync_space_to_apind(id, trigger="space_rule_change_apply")
                logger.info("APind sync result after space rule change apply: space_id=%s result=%s", id, sync_result)

            # refresh 후 최신 decision 상태를 응답에 반영
            await session.refresh(deliberation)
            if history is not None:
                await session.refresh(history)
            updated_summary = detail.proposal.model_copy(update={"status": _proposal_status(deliberation), "decided_at": now})
            message_map = {
                "APPLY": "룰 변경을 적용했습니다.",
                "KEEP": "기존 룰을 유지하기로 결정했습니다.",
                "REWORK_REQUESTED": "룰 변경 제안을 재검토 요청했습니다.",
            }
            return SpaceRuleChangeDecisionResponse(
                proposal=updated_summary,
                applied_history_id=history.id if history else None,
                applied_rule_set_id=rule_set.id if request.decision == "APPLY" else None,
                applied_rule_revision=SpaceRuleRevision(**_rule_revision_payload(history)) if history else None,
                message=message_map[request.decision],
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 룰 변경 결정 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/{id}/rule-change/logs",
    response_model=SpaceRuleChangeLogListResponse,
    description="[화면ID: RCL-01][화면명: 룰 변경 로그 목록] 공간 룰 변경 적용 이력을 최신순으로 조회합니다.",
    openapi_extra={"summary": "공간 룰 변경 로그 목록", "x-summary-kr": "공간 룰 변경 로그 목록", "x-screen-ids": ["RCL-01"]},
)
async def get_space_rule_change_logs(
    id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
    user_data: dict | None = Depends(get_user_from_token_optional),
):
    try:
        response_locale = normalize_locale(locale or accept_language)
        async for session in get_async_db():
            space, _ = await _load_space_and_rule_set(session, id)
            if space.status in SPACE_STATUS_PRIVATE and (not user_data or _space_owner_user_id(space) != int(user_data["user_id"])):
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})
            stmt = (
                select(SpaceRuleSetHistory)
                .join(SpaceRuleSet, SpaceRuleSet.id == SpaceRuleSetHistory.space_rule_set_id)
                .where(
                    SpaceRuleSet.space_id == id,
                    SpaceRuleSet.deleted_at.is_(None),
                    SpaceRuleSetHistory.deleted_at.is_(None),
                )
                .order_by(SpaceRuleSetHistory.created_at.desc(), SpaceRuleSetHistory.id.desc())
            )
            result = await session.execute(stmt)
            histories = [
                history
                for history in result.scalars().all()
                if isinstance(history.after, dict) and isinstance(history.after.get("space_rule_change"), dict)
            ]
            items = [_rule_change_log_item(history, id, response_locale) for history in histories]
            return SpaceRuleChangeLogListResponse(space_id=id, items=items, total_count=len(items))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 룰 변경 로그 목록 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/{id}/rule-change/logs/{log_id}",
    response_model=SpaceRuleChangeLogDetailResponse,
    description="[화면ID: RCL-02][화면명: 기록 상세] 공간 룰 변경 로그 상세와 before/after 비교를 조회합니다.",
    openapi_extra={"summary": "공간 룰 변경 로그 상세", "x-summary-kr": "공간 룰 변경 로그 상세", "x-screen-ids": ["RCL-02"]},
)
async def get_space_rule_change_log_detail(
    id: int,
    log_id: str,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
    user_data: dict | None = Depends(get_user_from_token_optional),
):
    try:
        response_locale = normalize_locale(locale or accept_language)
        async for session in get_async_db():
            space, _ = await _load_space_and_rule_set(session, id)
            if space.status in SPACE_STATUS_PRIVATE and (not user_data or _space_owner_user_id(space) != int(user_data["user_id"])):
                rc = ResponseCodes.Space.NOT_FOUND
                raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})
            history = await _load_rule_change_log_history(session, id, log_id)
            before_admin = (history.before or {}).get("admin_rules") if isinstance(history.before, dict) else {}
            after_admin = (history.after or {}).get("admin_rules") if isinstance(history.after, dict) else {}
            before_admin = before_admin if isinstance(before_admin, dict) else {}
            after_admin = after_admin if isinstance(after_admin, dict) else {}
            comparison: list[SpaceRuleChangeComparisonItem] = []
            for key in before_admin.keys() | after_admin.keys():
                if before_admin.get(key) == after_admin.get(key):
                    continue
                comparison.append(
                    SpaceRuleChangeComparisonItem(
                        field_key=key,
                        label=_rule_change_label(key, locale=response_locale),
                        current_value=before_admin.get(key),
                        proposed_value=after_admin.get(key),
                        reason=_rule_value_to_text("적용된 룰 변경 로그", response_locale),
                        source="SPACE_RULE_CHANGE_LOG",
                        applicable=True,
                    )
                )
            return SpaceRuleChangeLogDetailResponse(
                log=_rule_change_log_item(history, id, response_locale),
                before=history.before,
                after=history.after,
                comparison=comparison,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"공간 룰 변경 로그 상세 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        rc = ResponseCodes.Space.SERVER_ERROR
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


def _calendar_entry_response(entry: SpaceCalendarEntry) -> SpaceCalendarEntryResponse:
    event = getattr(entry, "event", None)
    return SpaceCalendarEntryResponse(
        id=int(entry.id),
        entry_type=entry.entry_type,
        start_at=entry.start_at,
        end_at=entry.end_at,
        is_active=bool(entry.is_active) and not is_cancelled_event_booking(entry),
        event_id=entry.event_id,
        reservation_type=getattr(event, "reservation_type", None) if event else None,
        reference_code=entry.reference_code,
        reason=entry.reason,
    )


@router.put(
    "/{id}/weekly-operating-schedule",
    response_model=SpaceResponse,
    openapi_extra={"summary": "주간 운영 일정 저장", "x-summary-kr": "주간 운영 일정 저장"},
)
async def update_weekly_operating_schedule(
    id: int,
    request: WeeklyOperatingScheduleRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    space = (await db.execute(select(Space).where(Space.id == id, Space.deleted_at.is_(None)).with_for_update())).scalar_one_or_none()
    if space is None:
        raise HTTPException(status_code=404, detail={"code": "SPACE_NOT_FOUND", "content": "공간을 찾을 수 없습니다."})
    _require_space_owner(space, user_data)
    try:
        schedule = validate_weekly_schedule(request.model_dump(mode="json"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_WEEKLY_SCHEDULE", "content": str(exc)}) from exc
    if request.timezone:
        # zoneinfo is resolved by the shared service; invalid names must not be persisted.
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo(request.timezone)
        except ZoneInfoNotFoundError as exc:
            raise HTTPException(status_code=422, detail={"code": "INVALID_TIMEZONE", "content": "유효한 IANA 시간대가 아닙니다."}) from exc
        space.timezone = request.timezone
    space.weekly_operating_schedule = schedule
    await db.commit()
    space = (await db.execute(
        select(Space)
        .where(Space.id == id)
        .options(
            selectinload(Space.space_characteristics).selectinload(SpaceCharacteristic.characteristic),
            selectinload(Space.space_temporal_patterns).selectinload(SpaceTemporalPattern.temporal_pattern),
            selectinload(Space.space_outcome_affordances).selectinload(SpaceOutcomeAffordance.outcome_affordance),
            selectinload(Space.space_governance_modes).selectinload(SpaceGovernanceMode.governance_mode),
            selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
            selectinload(Space.space_images),
            selectinload(Space.space_rule_sets),
        )
    )).scalar_one()
    return _space_response(space)


@router.get(
    "/{id}/availability",
    response_model=SpaceAvailabilityResponse,
    openapi_extra={"summary": "공간 예약 가능 여부", "x-summary-kr": "공간 예약 가능 여부"},
)
async def get_space_availability(
    id: int,
    start_at: datetime = Query(..., description="ISO 8601. Offset omitted means space timezone."),
    end_at: datetime = Query(..., description="ISO 8601. Offset omitted means space timezone."),
    db: AsyncSession = Depends(get_async_db),
):
    space = (await db.execute(select(Space).where(Space.id == id, Space.deleted_at.is_(None), provider_available()))).scalar_one_or_none()
    if space is None:
        raise HTTPException(status_code=404, detail={"code": "SPACE_NOT_FOUND", "content": "공간을 찾을 수 없습니다."})
    zone = space_zone(space)
    start_utc, end_utc = as_utc_naive(start_at, zone), as_utc_naive(end_at, zone)
    if end_utc <= start_utc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_RESERVATION_WINDOW", "content": "종료 시각은 시작 시각보다 늦어야 합니다."})
    schedule_code = schedule_availability_code(space, start_utc, end_utc)
    # Occupied bookings and owner blocks always win over any schedule-adjustment suggestion.
    conflict = await find_calendar_conflict(db, space_id=id, start_at=start_utc, end_at=end_utc)
    if conflict is not None:
        occupied_details = conflict_occupancy_details(conflict, zone)
        occupied_time_label = occupied_details["occupied_time_label"]
        return SpaceAvailabilityResponse(
            available=False,
            code=conflict.code,
            message=(f"이미 점유된 시간입니다. ({occupied_time_label})" if occupied_time_label else "이미 점유된 시간입니다."),
            **occupied_details,
        )
    if schedule_code is not None:
        adjustment_type = {
            "SPACE_OUTSIDE_OPERATING_HOURS": "LIGHT_DELIBERATION",
            "SPACE_CLOSED_WEEKDAY": "GENERAL_DELIBERATION",
            "SPACE_CLOSED_HOLIDAY": "GENERAL_DELIBERATION",
        }.get(schedule_code)
        message = {
            "SPACE_OUTSIDE_OPERATING_HOURS": "정기 운영 시간 일부를 벗어났습니다. 간단 조정으로 검토할 수 있습니다.",
            "SPACE_CLOSED_WEEKDAY": "정기 미운영 요일입니다. 함께 조정으로 공간 제공자의 예외 승인이 필요합니다.",
            "SPACE_CLOSED_HOLIDAY": "공휴일 휴무입니다. 함께 조정으로 공간 제공자의 명시적 예외 승인이 필요합니다.",
            "SPACE_OUTSIDE_OPERATION_PERIOD": "공간의 운영 기간 밖입니다.",
        }[schedule_code]
        return SpaceAvailabilityResponse(
            available=False,
            code=schedule_code,
            message=message,
            adjustment_available=adjustment_type is not None,
            adjustment_type=adjustment_type,
            timezone=str(zone),
        )
    return SpaceAvailabilityResponse(available=True, timezone=str(zone))


@router.get(
    "/{id}/occupied-windows",
    response_model=SpaceOccupiedWindowsResponse,
    summary="예약자용 공간 점유 시간 조회",
    description="공간 시간대 기준으로 시작일과 종료일을 포함한 최대 31일의 예약 및 명시적으로 막아 둔 점유 구간을 반환합니다.",
)
async def get_space_occupied_windows(
    id: int,
    from_date: date = Query(...),
    to_date: date = Query(...),
    db: AsyncSession = Depends(get_async_db),
):
    if to_date < from_date or (to_date - from_date).days >= 31 or from_date == date.min or to_date == date.max:
        raise HTTPException(status_code=422, detail={"code": "INVALID_DATE_RANGE", "content": "날짜 범위는 시작일과 종료일을 포함해 최대 31일입니다."})
    space = (await db.execute(select(Space).where(
        Space.id == id, Space.deleted_at.is_(None), Space.status == "completed", provider_available(),
    ))).scalar_one_or_none()
    if space is None:
        raise HTTPException(status_code=404, detail={"code": "SPACE_NOT_FOUND", "content": "공간을 찾을 수 없습니다."})
    zone = space_zone(space)
    start_utc = as_utc_naive(datetime.combine(from_date, time.min), zone)
    end_utc = as_utc_naive(datetime.combine(to_date + timedelta(days=1), time.min), zone)
    windows = await list_occupied_windows(db, space_id=id, start_at=start_utc, end_at=end_utc, zone=zone)
    return SpaceOccupiedWindowsResponse(
        timezone=str(zone),
        windows=[SpaceOccupiedWindow(start_at=start, end_at=end) for start, end in windows],
    )


@router.get(
    "/{id}/calendar",
    response_model=SpaceCalendarListResponse,
    openapi_extra={"summary": "공간 캘린더 조회", "x-summary-kr": "공간 캘린더 조회"},
)
async def list_space_calendar(
    id: int,
    from_date: date = Query(...),
    to_date: date = Query(...),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    space = (await db.execute(select(Space).where(Space.id == id, Space.deleted_at.is_(None)))).scalar_one_or_none()
    if space is None:
        raise HTTPException(status_code=404, detail={"code": "SPACE_NOT_FOUND", "content": "공간을 찾을 수 없습니다."})
    _require_space_owner(space, user_data)
    if to_date < from_date:
        raise HTTPException(status_code=422, detail={"code": "INVALID_DATE_RANGE", "content": "to_date는 from_date보다 빠를 수 없습니다."})
    zone = space_zone(space)
    start_utc = as_utc_naive(datetime.combine(from_date, time.min), zone)
    end_utc = as_utc_naive(datetime.combine(to_date + timedelta(days=1), time.min), zone)
    result = await db.execute(
        select(SpaceCalendarEntry)
        .where(
            SpaceCalendarEntry.space_id == id,
            SpaceCalendarEntry.deleted_at.is_(None),
            SpaceCalendarEntry.start_at < end_utc,
            SpaceCalendarEntry.end_at > start_utc,
        )
        .options(selectinload(SpaceCalendarEntry.event))
        .order_by(SpaceCalendarEntry.start_at, SpaceCalendarEntry.id)
    )
    return SpaceCalendarListResponse(timezone=str(zone), entries=[_calendar_entry_response(entry) for entry in result.scalars().all()])


@router.post(
    "/{id}/calendar/blocks",
    response_model=SpaceCalendarEntryResponse,
    openapi_extra={"summary": "공간 일정 막기 또는 휴무 등록", "x-summary-kr": "공간 일정 막기 또는 휴무 등록"},
)
async def create_space_calendar_block(
    id: int,
    request: SpaceCalendarBlockRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    space = (await db.execute(select(Space).where(Space.id == id, Space.deleted_at.is_(None)).with_for_update())).scalar_one_or_none()
    if space is None:
        raise HTTPException(status_code=404, detail={"code": "SPACE_NOT_FOUND", "content": "공간을 찾을 수 없습니다."})
    _require_space_owner(space, user_data)
    zone = space_zone(space)
    start_utc = as_utc_naive(datetime.combine(request.calendar_date, time.min), zone)
    end_utc = as_utc_naive(datetime.combine(request.calendar_date + timedelta(days=1), time.min), zone)
    conflict = await find_calendar_conflict(db, space_id=id, start_at=start_utc, end_at=end_utc)
    if conflict is not None:
        raise HTTPException(status_code=409, detail={"code": "SPACE_BLOCK_CONFLICT", "content": "확정된 예약 또는 기존 일정과 겹쳐 일정 막기/휴무를 저장할 수 없습니다."})
    entry = SpaceCalendarEntry(
        space_id=id,
        created_by_user_id=int(user_data["user_id"]),
        entry_type=request.entry_type,
        start_at=start_utc,
        end_at=end_utc,
        reason=request.reason,
        reference_code=f"{request.entry_type}-{request.calendar_date.isoformat()}",
    )
    db.add(entry)
    await db.commit()
    await db.refresh(entry)
    return _calendar_entry_response(entry)


@router.delete(
    "/{id}/calendar/entries/{entry_id}",
    status_code=204,
    openapi_extra={"summary": "공간 일정 막기 또는 휴무 삭제", "x-summary-kr": "공간 일정 막기 또는 휴무 삭제"},
)
async def delete_space_calendar_block(
    id: int,
    entry_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    entry = (await db.execute(
        select(SpaceCalendarEntry)
        .join(Space, Space.id == SpaceCalendarEntry.space_id)
        .where(SpaceCalendarEntry.id == entry_id, SpaceCalendarEntry.space_id == id, SpaceCalendarEntry.deleted_at.is_(None))
        .options(selectinload(SpaceCalendarEntry.space))
    )).scalar_one_or_none()
    if entry is None:
        raise HTTPException(status_code=404, detail={"code": "SPACE_CALENDAR_ENTRY_NOT_FOUND", "content": "캘린더 항목을 찾을 수 없습니다."})
    _require_space_owner(entry.space, user_data)
    if entry.entry_type not in {OWNER_BLOCK_ENTRY, HOLIDAY_ENTRY}:
        raise HTTPException(status_code=409, detail={"code": "SPACE_CALENDAR_ENTRY_DELETE_FORBIDDEN", "content": "예약 점유 항목은 이 API로 삭제할 수 없습니다."})
    entry.is_active = False
    await db.commit()
