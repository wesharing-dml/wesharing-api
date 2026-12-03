"""Reservation evidence rules shared verbatim with dml-api's settlement adapter.

Only stored reservation/approval times and audited operator corrections qualify.
Space opening hours and guessed clock values are deliberately never consulted.
"""
import hashlib
import json
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
EVENT_FIELDS = ("activity_date", "activity_end_date", "start_time", "end_time",
                "activity_start_at", "activity_end_at", "approved_operation_conditions")


def utc_time(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime):
        raise ValueError("A recorded datetime is required")
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def iso(value):
    return utc_time(value).isoformat() + "Z"


def source_fingerprint(event):
    values = {key: event.get(key) for key in EVENT_FIELDS}
    for key in ("activity_start_at", "activity_end_at"):
        if values[key] is not None:
            try:
                values[key] = iso(values[key])
            except (TypeError, ValueError):
                pass
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


def reservation_evidence(event, correction=None):
    """Return a UTC window and its provenance, or None without inventing evidence."""
    approved = event.get("approved_operation_conditions") or {}
    pairs = []
    if correction and correction.get("source_fingerprint") == source_fingerprint(event):
        pairs.append((correction.get("start_at"), correction.get("end_at"), "ADMIN_RECORDED_EVIDENCE"))
    elif approved.get("confirmed_at") and (approved.get("start_at") or approved.get("end_at")):
        pairs.append((approved.get("start_at"), approved.get("end_at"), "APPROVED_RESERVATION"))
    elif event.get("activity_start_at") is not None or event.get("activity_end_at") is not None:
        pairs.append((event.get("activity_start_at"), event.get("activity_end_at"), "RESERVATION_UTC"))
    else:
        # Require both clocks. Helpers that default to midnight/end-of-day are
        # appropriate for search filters, never for financial evidence.
        try:
            day = date.fromisoformat(event["activity_date"])
            last = date.fromisoformat(event.get("activity_end_date") or event["activity_date"])
            start = time.fromisoformat(event["start_time"])
            end = time.fromisoformat(event["end_time"])
            if start.tzinfo or end.tzinfo:
                return None
            pairs.append((datetime.combine(day, start, KST), datetime.combine(last, end, KST), "RESERVATION_LEGACY_KST"))
        except (KeyError, TypeError, ValueError):
            return None
    # An invalid authoritative pair is a review case; do not mix pieces from
    # different sources or silently fall back to a changed reservation.
    if not pairs:
        return None
    start, end, source = pairs[0]
    try:
        start, end = utc_time(start), utc_time(end)
    except (TypeError, ValueError):
        return None
    if end <= start:
        return None
    return {"start_at": iso(start), "end_at": iso(end), "source": source}


def review_item(payment, event, space, code="RESERVATION_TIME_REQUIRED"):
    end = (event.get("approved_operation_conditions") or {}).get("end_at") or event.get("activity_end_at")
    try:
        month = utc_time(end).replace(tzinfo=timezone.utc).astimezone(KST).strftime("%Y-%m")
    except (TypeError, ValueError):
        month = None
    recorded = {key: str(event[key]) if event.get(key) is not None else None
                for key in EVENT_FIELDS if key != "approved_operation_conditions"}
    for key in ("activity_start_at", "activity_end_at"):
        if recorded[key] is not None:
            try:
                recorded[key] = iso(recorded[key])
            except (TypeError, ValueError):
                pass
    return {"payment_id": payment["id"], "event_id": payment["event_id"],
            "space_id": space["id"], "space_name": space["name"],
            "event_title": event.get("title"), "code": code,
            "status_label": "정산 근거 확인 필요", "target_month": month,
            "source_fingerprint": source_fingerprint(event),
            "reservation": recorded}


def month_reviews(reviews, month):
    # If the end month itself is unknown it can affect any month. Keep it
    # visible and block confirmation until an operator supplies evidence.
    return sorted((item for item in reviews if item["target_month"] in (None, month)), key=lambda item: item["payment_id"])


def displayed_lines(calculation):
    blocked = {reason["payment_id"] for reason in calculation.get("block_reasons", []) if reason.get("payment_id")}
    return [{**line, "provider_amount": None if line["payment_id"] in blocked else line["provider_amount"]}
            for line in calculation.get("rows", [])]
