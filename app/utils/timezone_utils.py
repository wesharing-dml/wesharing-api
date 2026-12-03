from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


UTC = timezone.utc
KST = ZoneInfo("Asia/Seoul")


def utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def kst_now() -> datetime:
    return datetime.now(UTC).astimezone(KST)


def kst_today() -> date:
    return kst_now().date()


def ensure_utc_naive(value: datetime | None, *, assume_tz: ZoneInfo | timezone = KST) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=assume_tz)
    return value.astimezone(UTC).replace(tzinfo=None)


def parse_iso_datetime_to_utc_naive(value: str | datetime | None, *, assume_tz: ZoneInfo | timezone = UTC) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return ensure_utc_naive(value, assume_tz=assume_tz)
    raw = str(value).strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = f"{raw[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return ensure_utc_naive(parsed, assume_tz=assume_tz)


def utc_naive_to_kst(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    utc_value = ensure_utc_naive(value, assume_tz=UTC)
    if utc_value is None:
        return None
    return utc_value.replace(tzinfo=UTC).astimezone(KST)


def utc_naive_to_kst_date(value: datetime | None) -> date | None:
    kst_value = utc_naive_to_kst(value)
    return kst_value.date() if kst_value is not None else None


def parse_date(value: str | date | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def parse_hhmm(value: str | time | None) -> time | None:
    if value is None:
        return None
    if isinstance(value, time):
        return value
    try:
        return datetime.strptime(str(value).strip(), "%H:%M").time()
    except (TypeError, ValueError):
        return None


def local_date_time_to_utc_naive(
    date_value: str | date | None,
    time_value: str | time | None,
    *,
    source_tz: ZoneInfo | timezone = KST,
    default_time: time | None = None,
) -> datetime | None:
    parsed_date = parse_date(date_value)
    parsed_time = parse_hhmm(time_value) or default_time
    if parsed_date is None or parsed_time is None:
        return None
    local_dt = datetime.combine(parsed_date, parsed_time, tzinfo=source_tz)
    return local_dt.astimezone(UTC).replace(tzinfo=None)


def event_window_from_legacy_kst(
    activity_date: str | None,
    start_time: str | None,
    activity_end_date: str | None = None,
    end_time: str | None = None,
) -> tuple[datetime, datetime] | None:
    start_at = local_date_time_to_utc_naive(activity_date, start_time, source_tz=KST, default_time=time(0, 0, 0))
    end_at = local_date_time_to_utc_naive(activity_end_date or activity_date, end_time, source_tz=KST, default_time=time(23, 59, 59))
    if start_at is None or end_at is None:
        return None
    if end_at <= start_at:
        end_at = end_at + timedelta(days=1)
    if end_at <= start_at:
        return None
    return start_at, end_at


def utc_naive_to_iso_z(value: datetime | None) -> str | None:
    if value is None:
        return None
    utc_value = ensure_utc_naive(value, assume_tz=UTC)
    if utc_value is None:
        return None
    return utc_value.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")
