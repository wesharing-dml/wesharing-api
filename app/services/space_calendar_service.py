"""Availability and occupancy rules shared by event payments and the space calendar APIs."""
from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import holidays
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.events import Event
from app.models.space_calendar_entries import SpaceCalendarEntry
from app.models.spaces import Space

DEFAULT_TIMEZONE = "Asia/Seoul"
BOOKING_ENTRY = "BOOKING"
OWNER_BLOCK_ENTRY = "OWNER_BLOCK"
HOLIDAY_ENTRY = "HOLIDAY"
ACTIVE_ENTRY_TYPES = {BOOKING_ENTRY, OWNER_BLOCK_ENTRY, HOLIDAY_ENTRY}
OCCUPYING_EVENT_LIFECYCLE_STATUSES = {"PAYMENT_COMPLETED", "EVENT_IN_PROGRESS"}
KOREAN_PUBLIC_HOLIDAYS = holidays.country_holidays("KR")


@dataclass
class CalendarConflict:
    code: str
    message: str
    entry: SpaceCalendarEntry | None = None
    event: Event | None = None
    window: tuple[datetime, datetime] | None = None


def _conflict_utc_window(conflict: CalendarConflict) -> tuple[datetime, datetime] | None:
    if conflict.window is not None:
        start_at, end_at = conflict.window
    elif conflict.entry is not None:
        start_at, end_at = conflict.entry.start_at, conflict.entry.end_at
    elif conflict.event is not None:
        start_at, end_at = conflict.event.activity_start_at, conflict.event.activity_end_at
    else:
        return None
    if start_at is None or end_at is None:
        return None
    return start_at, end_at


def conflict_occupancy_window(conflict: CalendarConflict, zone: ZoneInfo) -> tuple[datetime, datetime] | None:
    """Return the occupied interval in the space timezone without exposing reservation identity."""
    window = _conflict_utc_window(conflict)
    if window is None:
        return None
    return localize_utc(window[0], zone), localize_utc(window[1], zone)


def conflict_occupancy_details(conflict: CalendarConflict, zone: ZoneInfo) -> dict[str, str | None]:
    """Build a privacy-safe API payload for an occupied time conflict."""
    window = conflict_occupancy_window(conflict, zone)
    if window is None:
        return {
            "occupied_start_at": None,
            "occupied_end_at": None,
            "occupied_time_label": None,
            "timezone": str(zone),
        }
    start_at, end_at = window
    return {
        "occupied_start_at": start_at.isoformat(),
        "occupied_end_at": end_at.isoformat(),
        "occupied_time_label": f"{start_at.strftime('%Y.%m.%d %H:%M')} ~ {end_at.strftime('%Y.%m.%d %H:%M')}",
        "timezone": str(zone),
    }


def space_zone(space: Space) -> ZoneInfo:
    try:
        return ZoneInfo(str(space.timezone or DEFAULT_TIMEZONE))
    except ZoneInfoNotFoundError:
        return ZoneInfo(DEFAULT_TIMEZONE)


def as_utc_naive(value: datetime, zone: ZoneInfo) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=zone)
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def localize_utc(value: datetime, zone: ZoneInfo) -> datetime:
    return value.replace(tzinfo=timezone.utc).astimezone(zone)


def split_occupancy_segments(start_at: datetime, end_at: datetime, zone: ZoneInfo) -> list[tuple[datetime, datetime]]:
    """Return UTC intervals split at local midnight, without changing the logical reservation."""
    if end_at <= start_at:
        raise ValueError("end_at must be after start_at")
    start_local = localize_utc(start_at, zone)
    end_local = localize_utc(end_at, zone)
    cursor = start_local
    segments: list[tuple[datetime, datetime]] = []
    while cursor < end_local:
        next_midnight = datetime.combine(cursor.date() + timedelta(days=1), time.min, tzinfo=zone)
        segment_end = min(end_local, next_midnight)
        segments.append((cursor.astimezone(timezone.utc).replace(tzinfo=None), segment_end.astimezone(timezone.utc).replace(tzinfo=None)))
        cursor = segment_end
    return segments


def event_booking_windows(event: Event) -> list[tuple[datetime, datetime]]:
    """A date range reserves the same daily hours on each selected date."""
    if event.activity_start_at is None or event.activity_end_at is None:
        return []
    try:
        first = date.fromisoformat(event.activity_date)
        last = date.fromisoformat(event.activity_end_date) if event.activity_end_date else first
        start = time.fromisoformat(event.start_time)
        end = time.fromisoformat(event.end_time)
    except (TypeError, ValueError):
        return [(event.activity_start_at, event.activity_end_at)]
    if last <= first:
        return [(event.activity_start_at, event.activity_end_at)]
    zone = ZoneInfo(DEFAULT_TIMEZONE)
    windows = []
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        start_local = datetime.combine(day, start, tzinfo=zone)
        end_local = datetime.combine(day + (timedelta(days=1) if end <= start else timedelta()), end, tzinfo=zone)
        windows.append((as_utc_naive(start_local, zone), as_utc_naive(end_local, zone)))
    return windows


def occupied_event_windows(event: Event) -> list[tuple[datetime, datetime]]:
    if getattr(event, "lifecycle_status", None) == "CANCELLED" or getattr(event, "status", None) == "cancelled":
        return []
    windows = event_booking_windows(event)
    ended_at = getattr(event, "early_ended_at", None)
    if ended_at is None:
        return windows
    return [(start, min(end, ended_at)) for start, end in windows if start < ended_at]


def is_closed_holiday(space: Space, local_date: date) -> bool:
    hours = space.opening_hours if isinstance(space.opening_hours, dict) else {}
    policy = str(hours.get("holidays") or hours.get("공휴일") or hours.get("holiday") or "").strip().lower()
    return policy in {"closed", "휴무", "휴업", "쉬는 날"} and local_date in KOREAN_PUBLIC_HOLIDAYS


def _schedule_days(schedule: dict[str, Any]) -> list[dict[str, Any]]:
    raw_days = schedule.get("days") or schedule.get("weekly") or []
    return [item for item in raw_days if isinstance(item, dict)]


def validate_weekly_schedule(schedule: dict[str, Any]) -> dict[str, Any]:
    period_type = str(schedule.get("period_type") or "ALWAYS").upper()
    if period_type not in {"ALWAYS", "SPECIFIC"}:
        raise ValueError("period_type must be ALWAYS or SPECIFIC")
    if period_type == "SPECIFIC" and (not schedule.get("start_date") or not schedule.get("end_date")):
        raise ValueError("SPECIFIC schedule requires start_date and end_date")
    if period_type == "SPECIFIC" and str(schedule["start_date"]) > str(schedule["end_date"]):
        raise ValueError("start_date must not be after end_date")
    normalized_days: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in _schedule_days(schedule):
        weekday = int(item.get("weekday"))
        if weekday < 0 or weekday > 6 or weekday in seen:
            raise ValueError("weekday must be unique and between 0 and 6")
        seen.add(weekday)
        enabled = bool(item.get("enabled", True))
        start_time = item.get("start_time")
        end_time = item.get("end_time")
        if enabled:
            try:
                time.fromisoformat(str(start_time))
                time.fromisoformat(str(end_time))
            except ValueError as exc:
                raise ValueError("start_time and end_time must be HH:MM") from exc
        normalized_days.append({"weekday": weekday, "enabled": enabled, "start_time": start_time, "end_time": end_time})
    if not normalized_days:
        raise ValueError("at least one weekly day is required")
    return {
        "period_type": period_type,
        "start_date": str(schedule.get("start_date")) if schedule.get("start_date") else None,
        "end_date": str(schedule.get("end_date")) if schedule.get("end_date") else None,
        "days": normalized_days,
    }


def _scheduled_window_for_date(schedule: dict[str, Any], local_date: date, zone: ZoneInfo) -> tuple[datetime, datetime] | None:
    if schedule.get("period_type") == "SPECIFIC":
        if not (str(schedule["start_date"]) <= local_date.isoformat() <= str(schedule["end_date"])):
            return None
    for item in _schedule_days(schedule):
        if int(item.get("weekday", -1)) != local_date.weekday() or not item.get("enabled", True):
            continue
        start = time.fromisoformat(str(item["start_time"]))
        end = time.fromisoformat(str(item["end_time"]))
        start_dt = datetime.combine(local_date, start, tzinfo=zone)
        end_date = local_date + timedelta(days=1) if end <= start else local_date
        return start_dt, datetime.combine(end_date, end, tzinfo=zone)
    return None


def _legacy_hours_for_date(space: Space, local_date: date) -> str:
    hours = space.opening_hours if isinstance(space.opening_hours, dict) else {}
    day_keys = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    weekday = local_date.weekday()
    key = day_keys[weekday]
    if "weekday" in hours or "weekend" in hours:
        default = hours.get("weekday" if weekday < 5 else "weekend")
        return str(hours.get(key, default) or "closed").strip() or "closed"
    if key in hours:
        return str(hours[key] or "").strip()
    return ""


def _legacy_window_for_date(space: Space, local_date: date, zone: ZoneInfo) -> tuple[datetime, datetime] | None:
    period_type = str(space.operation_period_type or "ALWAYS").upper()
    if period_type == "SPECIFIC":
        if not space.operation_start_date or not space.operation_end_date:
            return None
        if not (space.operation_start_date <= local_date <= space.operation_end_date):
            return None
    raw = _legacy_hours_for_date(space, local_date)
    if not raw:
        # Legacy spaces without a parseable per-day value retain their existing availability behavior.
        return (datetime.combine(local_date, time.min, tzinfo=zone), datetime.combine(local_date + timedelta(days=1), time.min, tzinfo=zone))
    normalized = raw.replace("–", "-").replace("~", "-").replace(" ", "")
    if normalized.lower() in {"closed", "휴무", "없음", "-"} or "closed" in normalized.lower():
        return None
    parts = normalized.split("-")
    if len(parts) != 2:
        return None
    try:
        start, end = time.fromisoformat(parts[0]), time.fromisoformat(parts[1])
    except ValueError:
        return None
    start_dt = datetime.combine(local_date, start, tzinfo=zone)
    end_date = local_date + timedelta(days=1) if end <= start else local_date
    return start_dt, datetime.combine(end_date, end, tzinfo=zone)


def _is_outside_operation_period(space: Space, local_date: date) -> bool:
    schedule = space.weekly_operating_schedule
    if isinstance(schedule, dict) and str(schedule.get("period_type") or "ALWAYS").upper() == "SPECIFIC":
        return not (str(schedule.get("start_date") or "") <= local_date.isoformat() <= str(schedule.get("end_date") or ""))
    if str(space.operation_period_type or "ALWAYS").upper() == "SPECIFIC":
        return not (space.operation_start_date and space.operation_end_date and space.operation_start_date <= local_date <= space.operation_end_date)
    return False


def _is_closed_weekday(space: Space, local_date: date) -> bool:
    schedule = space.weekly_operating_schedule
    if isinstance(schedule, dict):
        day = next((item for item in _schedule_days(schedule) if int(item.get("weekday", -1)) == local_date.weekday()), None)
        return day is None or not bool(day.get("enabled", True))
    raw = _legacy_hours_for_date(space, local_date).lower()
    return raw in {"closed", "휴무", "없음", "-"} or "closed" in raw


def schedule_availability_code(space: Space, start_at: datetime, end_at: datetime) -> str | None:
    """Classify weekly-schedule mismatches so callers can route them to the correct review path."""
    schedule = space.weekly_operating_schedule
    zone = space_zone(space)
    start_local = localize_utc(start_at, zone)
    end_local = localize_utc(end_at, zone)
    cursor = start_local
    while cursor < end_local:
        if _is_outside_operation_period(space, cursor.date()):
            return "SPACE_OUTSIDE_OPERATION_PERIOD"
        if is_closed_holiday(space, cursor.date()):
            return "SPACE_CLOSED_HOLIDAY"
        schedule_window = _scheduled_window_for_date if isinstance(schedule, dict) else lambda _, local_date, local_zone: _legacy_window_for_date(space, local_date, local_zone)
        windows = [schedule_window(schedule if isinstance(schedule, dict) else {}, cursor.date() + timedelta(days=offset), zone) for offset in (-1, 0)]
        # Yesterday's overnight window and today's window can overlap or touch.
        covered_until = cursor
        for window in windows:
            if window is not None and window[0] <= covered_until < window[1]:
                covered_until = window[1]
        segment_end = min(end_local, datetime.combine(cursor.date() + timedelta(days=1), time.min, tzinfo=zone))
        if covered_until == cursor:
            return "SPACE_CLOSED_WEEKDAY" if _is_closed_weekday(space, cursor.date()) else "SPACE_OUTSIDE_OPERATING_HOURS"
        if segment_end > covered_until:
            return "SPACE_OUTSIDE_OPERATING_HOURS"
        cursor = segment_end
    return None


def is_within_new_schedule(space: Space, start_at: datetime, end_at: datetime) -> bool:
    """Compatibility wrapper for callers that only need a yes/no schedule result."""
    return schedule_availability_code(space, start_at, end_at) is None


def event_schedule_availability_code(space: Space, event: Event) -> str | None:
    for start_at, end_at in event_booking_windows(event):
        code = schedule_availability_code(space, start_at, end_at)
        if code is not None:
            return code
    return None


def has_approved_schedule_exception(event: Event, schedule_code: str) -> bool:
    result = event.proposal_check_result if isinstance(event.proposal_check_result, dict) else {}
    exception = result.get("schedule_exception") if isinstance(result.get("schedule_exception"), dict) else {}
    return (
        event.status == "risk_completed"
        and exception.get("status") == "APPROVED"
        and schedule_code in {"SPACE_OUTSIDE_OPERATING_HOURS", "SPACE_CLOSED_WEEKDAY", "SPACE_CLOSED_HOLIDAY"}
        and exception.get("kind") == schedule_code
        and (schedule_code == "SPACE_OUTSIDE_OPERATING_HOURS" or exception.get("approval_type") == "GENERAL_DELIBERATION")
        and exception.get("activity_start_at") == (event.activity_start_at.isoformat() if event.activity_start_at else None)
        and exception.get("activity_end_at") == (event.activity_end_at.isoformat() if event.activity_end_at else None)
    )


async def _iter_calendar_conflicts(
    db: AsyncSession,
    *,
    space_id: int,
    start_at: datetime,
    end_at: datetime,
    exclude_event_id: int | None = None,
) -> AsyncIterator[CalendarConflict]:
    entry_conditions = [
        SpaceCalendarEntry.space_id == space_id,
        SpaceCalendarEntry.deleted_at.is_(None),
        SpaceCalendarEntry.is_active.is_(True),
        SpaceCalendarEntry.entry_type.in_(ACTIVE_ENTRY_TYPES),
        SpaceCalendarEntry.start_at < end_at,
        SpaceCalendarEntry.end_at > start_at,
    ]
    if exclude_event_id is not None:
        entry_conditions.append(or_(SpaceCalendarEntry.event_id.is_(None), SpaceCalendarEntry.event_id != exclude_event_id))
    entries = (await db.execute(
        select(SpaceCalendarEntry).where(*entry_conditions)
        .options(selectinload(SpaceCalendarEntry.event))
        .order_by(SpaceCalendarEntry.start_at)
    )).scalars()
    for entry in entries:
        if is_cancelled_event_booking(entry):
            continue
        if entry.entry_type == BOOKING_ENTRY and entry.event is not None:
            for candidate_start, candidate_end in occupied_event_windows(entry.event):
                if candidate_start < end_at and candidate_end > start_at:
                    yield CalendarConflict("SPACE_TIME_OCCUPIED", "The requested time is already occupied.",
                                           entry=entry, window=(candidate_start, candidate_end))
        else:
            yield CalendarConflict("SPACE_TIME_OCCUPIED", "The requested time is already occupied.", entry=entry)

    # During rollout, confirmed legacy events do not have a calendar entry. They remain blockers.
    event_conditions = [
        Event.space_id == space_id,
        Event.deleted_at.is_(None),
        or_(Event.lifecycle_status.is_(None), Event.lifecycle_status != "CANCELLED"),
        or_(Event.status.is_(None), Event.status != "cancelled"),
        or_(Event.lifecycle_status.in_(OCCUPYING_EVENT_LIFECYCLE_STATUSES), Event.early_ended_at.is_not(None)),
        Event.activity_start_at.is_not(None),
        Event.activity_end_at.is_not(None),
        Event.activity_start_at < end_at,
        Event.activity_end_at > start_at,
        ~select(SpaceCalendarEntry.id).where(
            SpaceCalendarEntry.event_id == Event.id,
            SpaceCalendarEntry.deleted_at.is_(None),
        ).exists(),
    ]
    if exclude_event_id is not None:
        event_conditions.append(Event.id != exclude_event_id)
    for event in (await db.execute(select(Event).where(*event_conditions).order_by(Event.activity_start_at))).scalars():
        for candidate_start, candidate_end in occupied_event_windows(event):
            if candidate_start < end_at and candidate_end > start_at:
                yield CalendarConflict("SPACE_TIME_OCCUPIED", "The requested time is already occupied.",
                                       event=event, window=(candidate_start, candidate_end))


async def find_calendar_conflict(
    db: AsyncSession,
    *,
    space_id: int,
    start_at: datetime,
    end_at: datetime,
    exclude_event_id: int | None = None,
) -> CalendarConflict | None:
    conflicts = _iter_calendar_conflicts(
        db, space_id=space_id, start_at=start_at, end_at=end_at, exclude_event_id=exclude_event_id,
    )
    try:
        return await anext(conflicts, None)
    finally:
        await conflicts.aclose()


async def list_occupied_windows(
    db: AsyncSession, *, space_id: int, start_at: datetime, end_at: datetime, zone: ZoneInfo,
) -> list[tuple[datetime, datetime]]:
    windows: set[tuple[datetime, datetime]] = set()
    async for conflict in _iter_calendar_conflicts(db, space_id=space_id, start_at=start_at, end_at=end_at):
        window = _conflict_utc_window(conflict)
        if window is not None:
            windows.add((max(window[0], start_at), min(window[1], end_at)))
    return [(localize_utc(start, zone), localize_utc(end, zone)) for start, end in sorted(windows)]


async def create_event_occupancy(db: AsyncSession, *, event: Event, user_id: int | None = None) -> None:
    """Lock the space and create all occupancy segments. Must run before payment completion commit."""
    space = (await db.execute(select(Space).where(Space.id == event.space_id, Space.deleted_at.is_(None)).with_for_update())).scalar_one_or_none()
    if space is None:
        raise ValueError("space not found")
    if event.activity_start_at is None or event.activity_end_at is None:
        raise ValueError("event schedule is missing")
    windows = event_booking_windows(event)
    for start_at, end_at in windows:
        schedule_code = schedule_availability_code(space, start_at, end_at)
        if schedule_code is not None and not has_approved_schedule_exception(event, schedule_code):
            raise ValueError("outside operating schedule")
        conflict = await find_calendar_conflict(
            db, space_id=int(space.id), start_at=start_at, end_at=end_at, exclude_event_id=int(event.id)
        )
        if conflict is not None:
            raise CalendarConflictError(conflict)
    existing = (await db.execute(select(SpaceCalendarEntry.id).where(
        SpaceCalendarEntry.event_id == event.id,
        SpaceCalendarEntry.deleted_at.is_(None),
        SpaceCalendarEntry.is_active.is_(True),
    ).limit(1))).scalar_one_or_none()
    if existing is not None:
        return
    from app.services.space_provider_availability_service import assert_new_reservation_allowed
    await assert_new_reservation_allowed(db, event.space_id)
    for start_at, end_at in windows:
        for segment_start, segment_end in split_occupancy_segments(start_at, end_at, space_zone(space)):
            db.add(SpaceCalendarEntry(
                space_id=int(space.id), event_id=int(event.id), created_by_user_id=user_id or int(event.proposer_id),
                entry_type=BOOKING_ENTRY, start_at=segment_start, end_at=segment_end,
                reference_code=f"EVENT-{event.id}",
            ))


class CalendarConflictError(Exception):
    def __init__(self, conflict: CalendarConflict):
        super().__init__(conflict.message)
        self.conflict = conflict


async def release_remaining_event_occupancy(db: AsyncSession, event_id: int, *, ended_at: datetime) -> None:
    entries = (
        SpaceCalendarEntry.event_id == event_id,
        SpaceCalendarEntry.entry_type == BOOKING_ENTRY,
        SpaceCalendarEntry.deleted_at.is_(None),
        SpaceCalendarEntry.is_active.is_(True),
    )
    await db.execute(update(SpaceCalendarEntry).where(
        *entries, SpaceCalendarEntry.start_at < ended_at, SpaceCalendarEntry.end_at > ended_at,
    ).values(end_at=ended_at))
    await db.execute(update(SpaceCalendarEntry).where(
        *entries, SpaceCalendarEntry.start_at >= ended_at,
    ).values(is_active=False))


async def release_event_occupancy(db: AsyncSession, event_id: int) -> None:
    await db.execute(update(SpaceCalendarEntry).where(
        SpaceCalendarEntry.event_id == event_id,
        SpaceCalendarEntry.entry_type == BOOKING_ENTRY,
        SpaceCalendarEntry.deleted_at.is_(None),
        SpaceCalendarEntry.is_active.is_(True),
    ).values(is_active=False))


def is_cancelled_event_booking(entry: SpaceCalendarEntry) -> bool:
    event = entry.event
    return entry.entry_type == BOOKING_ENTRY and event is not None and (
        event.deleted_at is not None or event.lifecycle_status == "CANCELLED" or event.status == "cancelled"
    )
