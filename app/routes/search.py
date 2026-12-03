from app.services.space_provider_availability_service import provider_available
import math
from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config.base_config import config
from app.config.db import get_async_db
from app.models.events import Event
from app.models.spaces import Space
from app.schemas.search import UnifiedSearchItem, UnifiedSearchResponse
from app.utils.timezone_utils import event_window_from_legacy_kst, kst_today, utc_naive_to_kst_date

router = APIRouter(prefix="/search")


def _public_file_url(file_key: str | None) -> str | None:
    if not file_key:
        return None
    if file_key.startswith(("http://", "https://")):
        return file_key
    base = (config.AWS_S3_PUBLIC_BASE_URL or "").strip()
    if base:
        return f"{base.rstrip('/')}/{file_key.lstrip('/')}"
    bucket = (config.AWS_S3_BUCKET_NAME or "").strip()
    return f"https://{bucket}.s3.ap-northeast-2.amazonaws.com/{file_key.lstrip('/')}"


def _space_image_url(space: Space | None) -> str | None:
    if space is None:
        return None
    images = getattr(space, "space_images", None) or []
    for image in sorted(images, key=lambda item: (getattr(item, "sort", 0) or 0, getattr(item, "id", 0) or 0)):
        if getattr(image, "deleted_at", None) is None and getattr(image, "type", None) == "image":
            return _public_file_url(getattr(image, "key", None))
    return None


def _extract_lat_lng(space: Space | None) -> tuple[float, float] | None:
    if space is None or not isinstance(space.coordinate, dict):
        return None
    lat = space.coordinate.get("lat") or space.coordinate.get("latitude")
    lng = space.coordinate.get("lng") or space.coordinate.get("longitude")
    try:
        return float(lat), float(lng)
    except (TypeError, ValueError):
        return None


def _coordinate_payload(space: Space | None) -> dict[str, float] | None:
    coord = _extract_lat_lng(space)
    if coord is None:
        return None
    return {"lat": coord[0], "lng": coord[1]}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return radius * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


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


def _event_recruiting_status(event: Event) -> str:
    if event.lifecycle_status == "PAYMENT_COMPLETED":
        return "모집중"
    if event.lifecycle_status == "EVENT_IN_PROGRESS":
        return "진행중"
    if event.lifecycle_status == "EVENT_COMPLETED":
        return "종료"
    return "준비중"


def _event_utc_window(event: Event) -> tuple[datetime, datetime] | None:
    if event.activity_start_at and event.activity_end_at:
        return event.activity_start_at, event.activity_end_at
    return event_window_from_legacy_kst(
        event.activity_date,
        event.start_time,
        event.activity_end_date,
        event.end_time,
    )


def _event_space_keyword_condition(keyword_like: str):
    return Event.space.has(
        or_(
            Space.name.ilike(keyword_like),
            Space.address.ilike(keyword_like),
            Space.address_detail.ilike(keyword_like),
            Space.zip_code.ilike(keyword_like),
        )
    )


def _event_duplicate_key(event: Event) -> tuple[Any, ...]:
    window = _event_utc_window(event)
    if window is not None:
        start_key, end_key = window
    else:
        start_key = f"{event.activity_date or ''} {event.start_time or ''}".strip()
        end_key = f"{event.activity_end_date or event.activity_date or ''} {event.end_time or ''}".strip()
    return (
        int(event.space_id),
        int(event.proposer_id),
        (event.title or "").strip().lower(),
        start_key,
        end_key,
    )


def _event_dedupe_rank(event: Event) -> tuple[int, datetime, int]:
    lifecycle_rank = {
        "EVENT_IN_PROGRESS": 90,
        "PAYMENT_COMPLETED": 80,
        "PAYMENT_IN_PROGRESS": 70,
        "PAYMENT_PENDING": 60,
        "APPROVED": 50,
        "DELIBERATION_IN_PROGRESS": 45,
        "LIGHT_DELIBERATION_REQUIRED": 40,
        "GENERAL_DELIBERATION_REQUIRED": 40,
        "UNDER_REVIEW": 30,
        "PROPOSED": 20,
        "EVENT_COMPLETED": 10,
        "EXPIRED_UNPAID": 0,
        "CANCELLED": -10,
        "FAILED": -10,
    }.get(event.lifecycle_status or "", 0)
    return (lifecycle_rank, event.created_at or datetime.min, int(event.id or 0))


def _dedupe_events_by_identity(events: list[Event]) -> list[Event]:
    selected: dict[tuple[Any, ...], Event] = {}
    for event in events:
        key = _event_duplicate_key(event)
        current = selected.get(key)
        if current is None or _event_dedupe_rank(event) > _event_dedupe_rank(current):
            selected[key] = event
    return list(selected.values())


@router.get(
    "",
    response_model=UnifiedSearchResponse,
    description=(
        "Figma MAP 통합 검색 API. 전체/공간/이벤트 탭을 하나의 계약으로 조회합니다.\n"
        "- type=all|space|event\n"
        "- q는 빈 문자열 허용\n"
        "- date_preset=today|this_week|ended, recruiting_only=true, activity_types, fee_type 필터 지원\n"
        "- sw_lat, sw_lng, ne_lat, ne_lng를 함께 보내면 현재 지도 화면 Bounding Box 안의 결과만 조회합니다.\n"
        "- q 또는 상세 필터가 있으면 지도 위치 반경은 결과 제외 조건이 아니라 distance_km 표시/정렬 힌트로만 사용합니다."
    ),
    openapi_extra={"summary": "MAP 통합 검색", "x-summary-kr": "MAP 통합 검색"},
)
async def unified_search(
    q: str | None = Query(None, description="검색어. 빈 문자열이면 기본 목록"),
    type: Literal["all", "space", "event"] = Query("all", description="검색 유형"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    latitude: float | None = Query(None),
    longitude: float | None = Query(None),
    distance_km: float | None = Query(None, ge=0.1, le=50),
    sw_lat: float | None = Query(None, description="현재 지도 화면 남서쪽 위도. sw_lng, ne_lat, ne_lng와 함께 전달 시 Bounding Box 검색"),
    sw_lng: float | None = Query(None, description="현재 지도 화면 남서쪽 경도"),
    ne_lat: float | None = Query(None, description="현재 지도 화면 북동쪽 위도"),
    ne_lng: float | None = Query(None, description="현재 지도 화면 북동쪽 경도"),
    date_preset: Literal["all", "today", "this_week", "ended"] = Query("all", description="이벤트 날짜 필터. ended=종료 이벤트"),
    recruiting_only: bool = Query(False, description="true면 모집/예약 가능한 이벤트만 조회"),
    activity_types: list[str] = Query(default_factory=list, description="이벤트 활동 유형 필터"),
    fee_type: Literal["all", "free", "paid"] = Query("all", description="요금 필터. 공간은 fee_type, 이벤트는 현재 free로 간주"),
    db: AsyncSession = Depends(get_async_db),
):
    keyword = (q or "").strip()
    keyword_like = f"%{keyword}%"
    has_filter = bool(keyword or date_preset != "all" or recruiting_only or activity_types or fee_type != "all")
    bounds = _map_bounds(sw_lat, sw_lng, ne_lat, ne_lng)
    items: list[UnifiedSearchItem] = []

    if type in {"all", "space"}:
        conditions = [Space.deleted_at.is_(None), Space.status == "completed", provider_available()]
        if keyword:
            conditions.append(or_(Space.name.ilike(keyword_like), Space.address.ilike(keyword_like), Space.space_type.ilike(keyword_like), Space.memory_narrative.ilike(keyword_like)))
        if fee_type != "all":
            fee_label = "무료" if fee_type == "free" else "유료"
            conditions.append(Space.fee_type == fee_label)
        result = await db.execute(
            select(Space)
            .where(*conditions)
            .options(selectinload(Space.space_images))
            .order_by(Space.created_at.desc(), Space.id.desc())
        )
        for space in result.scalars().unique().all():
            coord = _extract_lat_lng(space)
            if not _coord_in_bounds(coord, bounds):
                continue
            dist = None
            if latitude is not None and longitude is not None:
                if coord is not None:
                    dist = round(_haversine_km(latitude, longitude, coord[0], coord[1]), 2)
                    if distance_km is not None and not has_filter and dist > distance_km:
                        continue
            tags = [tag for tag in [space.space_type, space.fee_type] if tag]
            items.append(
                UnifiedSearchItem(
                    type="space",
                    id=int(space.id),
                    title=space.name,
                    image=_space_image_url(space),
                    address=space.address,
                    coordinate=_coordinate_payload(space),
                    distance_km=dist,
                    category_tags=tags,
                    filter_tags=tags,
                    created_at=space.created_at,
                )
            )

    if type in {"all", "event"}:
        hidden_statuses = {
            "PROPOSED",
            "UNDER_REVIEW",
            "APPROVED",
            "PAYMENT_PENDING",
            "PAYMENT_IN_PROGRESS",
            "LIGHT_DELIBERATION_REQUIRED",
            "GENERAL_DELIBERATION_REQUIRED",
            "DELIBERATION_IN_PROGRESS",
            "CANCELLED",
            "FAILED",
            "EXPIRED_UNPAID",
        }
        conditions = [
            Event.deleted_at.is_(None),
            Event.lifecycle_status.notin_(hidden_statuses),
            Event.reservation_type != "SPACE_ONLY",
            Event.space.has(provider_available()),
        ]
        if keyword:
            conditions.append(or_(Event.title.ilike(keyword_like), Event.purpose.ilike(keyword_like), _event_space_keyword_condition(keyword_like)))
        result = await db.execute(
            select(Event)
            .where(*conditions)
            .options(selectinload(Event.space).selectinload(Space.space_images))
            .order_by(Event.created_at.desc(), Event.id.desc())
        )
        today = kst_today()
        week_end = today + timedelta(days=6)
        requested_activity_types = {item.strip() for item in activity_types if item and item.strip()}
        for event in _dedupe_events_by_identity(list(result.scalars().unique().all())):
            categories = [str(item).strip() for item in (event.categories or []) if str(item).strip()]
            if requested_activity_types and not requested_activity_types.intersection(categories):
                continue
            window = _event_utc_window(event)
            event_date = utc_naive_to_kst_date(window[0]) if window else None
            event_end_date = utc_naive_to_kst_date(window[1]) if window else event_date
            if date_preset == "today" and event_date != today:
                continue
            if date_preset == "this_week" and (event_date is None or not (today <= event_date <= week_end)):
                continue
            if date_preset == "ended" and event.lifecycle_status != "EVENT_COMPLETED" and (event_end_date is None or event_end_date >= today):
                continue
            if recruiting_only and event.lifecycle_status != "PAYMENT_COMPLETED":
                continue
            if fee_type == "paid":
                continue

            coord = _extract_lat_lng(event.space)
            if not _coord_in_bounds(coord, bounds):
                continue
            dist = None
            if latitude is not None and longitude is not None:
                if coord is not None:
                    dist = round(_haversine_km(latitude, longitude, coord[0], coord[1]), 2)
                    if distance_km is not None and not has_filter and dist > distance_km:
                        continue
            items.append(
                UnifiedSearchItem(
                    type="event",
                    id=int(event.id),
                    title=event.title,
                    image=_space_image_url(event.space),
                    address=event.space.address if event.space else None,
                    coordinate=_coordinate_payload(event.space),
                    space_id=int(event.space_id),
                    space_name=event.space.name if event.space else None,
                    activity_date=event.activity_date,
                    activity_end_date=event.activity_end_date,
                    start_time=event.start_time,
                    end_time=event.end_time,
                    activity_start_at=event.activity_start_at,
                    activity_end_at=event.activity_end_at,
                    recruiting_status=_event_recruiting_status(event),
                    distance_km=dist,
                    category_tags=categories,
                    filter_tags=categories + [_event_recruiting_status(event)],
                    created_at=event.created_at,
                )
            )

    if latitude is not None and longitude is not None and not has_filter:
        items.sort(key=lambda item: (item.distance_km is None, item.distance_km if item.distance_km is not None else float("inf"), item.created_at or datetime.min))
    else:
        items.sort(key=lambda item: item.created_at or datetime.min, reverse=True)

    page = items[offset : offset + limit]
    return UnifiedSearchResponse(query=keyword, type=type, items=page, total_count=len(items), limit=limit, offset=offset)
