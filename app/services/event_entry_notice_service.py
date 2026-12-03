from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.event_participants import EventParticipant
from app.models.events import Event
from app.models.push_notifications import PushNotification
from app.models.spaces import Space
from app.schemas.notifications import PushDeliveryStatus, PushNotificationType
from app.services.push_notification_service import enqueue_push_notification
from app.utils.timezone_utils import event_window_from_legacy_kst, utc_now_naive


EVENT_ENTRY_NOTICE_ACTION_CODE = "EVENT_ENTRY_NOTICE"


def first_text(*values: Any) -> str | None:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str):
            text = value.strip()
            if text:
                return text
            continue
        if isinstance(value, (list, tuple, set)):
            items = [str(item).strip() for item in value if str(item).strip()]
            if items:
                return ", ".join(items)
            continue
        return str(value)
    return None


def active_space_admin_rules(space: Space | None) -> dict[str, Any]:
    if space is None:
        return {}
    rule_sets = [
        rule_set
        for rule_set in (getattr(space, "space_rule_sets", None) or [])
        if getattr(rule_set, "deleted_at", None) is None
    ]
    active_rule_set = next((rule_set for rule_set in rule_sets if getattr(rule_set, "is_active", False)), None)
    if active_rule_set is None and rule_sets:
        active_rule_set = rule_sets[0]
    admin_rules = getattr(active_rule_set, "admin_rules", None) if active_rule_set is not None else None
    return admin_rules if isinstance(admin_rules, dict) else {}


async def load_space_for_entry_notice(db: AsyncSession, *, space_id: int | None) -> Space | None:
    """Load the space and its rules explicitly for async notification flows.

    Payment completion can touch the same Space row while creating calendar
    occupancy. Accessing an unloaded relationship after that operation triggers
    an implicit query, which AsyncSession cannot run from a normal attribute
    getter. Keep this lookup explicit instead.
    """
    if space_id is None:
        return None

    statement = (
        select(Space)
        .where(Space.id == int(space_id), Space.deleted_at.is_(None))
        .options(selectinload(Space.space_rule_sets))
    )
    return (await db.execute(statement)).scalar_one_or_none()


def entry_method_label(value: Any) -> str:
    raw = str(value or "").strip()
    compact = raw.upper().replace(" ", "").replace("-", "_")
    korean_compact = raw.replace(" ", "")
    if compact in {"SEPARATE_NOTICE", "SEPARATENOTICE", "SEPARATE_ENTRY_NOTICE", "SEPARATEENTRYNOTICE"}:
        return "별도 안내"
    if korean_compact in {"별도출입공지", "별도공지", "별도안내"}:
        return "별도 안내"
    if compact in {"FREE_ENTRY", "FREEENTRY"} or korean_compact in {"자유출입"}:
        return "자유 출입"
    if compact == "PASSWORD" or korean_compact == "비밀번호":
        return "비밀번호"
    if compact in {"MANAGER_CONFIRM", "MANAGERCONFIRM"} or korean_compact == "관리자확인":
        return "관리자 확인"
    return raw or "공간 안내에 따름"


def entry_notice_text(space: Space | None) -> str | None:
    admin_rules = active_space_admin_rules(space)
    return first_text(
        admin_rules.get("entry_notice"),
        admin_rules.get("entryNotice"),
        admin_rules.get("separate_entry_notice"),
        admin_rules.get("separateEntryNotice"),
        getattr(space, "entry_notice", None),
    )


def event_entry_notice_scheduled_at_utc(event: Event) -> datetime | None:
    if event.activity_start_at and event.activity_end_at:
        event_start = event.activity_start_at
    else:
        window = event_window_from_legacy_kst(
            event.activity_date,
            event.start_time,
            event.activity_end_date,
            event.end_time,
        )
        if window is None:
            return None
        event_start, _ = window
    return event_start - timedelta(hours=23, minutes=59)


def should_send_entry_notice(event: Event, *, space: Space | None = None) -> bool:
    space = space or event.space
    admin_rules = active_space_admin_rules(space)
    method = entry_method_label(
        first_text(
            admin_rules.get("entry_method"),
            admin_rules.get("entryMethod"),
            getattr(space, "entry_method", None),
        )
    )
    return method == "별도 안내" and bool(entry_notice_text(space))


async def enqueue_event_entry_notice_if_needed(
    db: AsyncSession,
    *,
    event: Event,
    user_id: int,
    deliver_immediately: bool = False,
    space: Space | None = None,
) -> PushNotification | None:
    entry_space = space or await load_space_for_entry_notice(db, space_id=event.space_id)
    if not should_send_entry_notice(event, space=entry_space):
        return None

    notice = entry_notice_text(entry_space)
    if not notice:
        return None

    existing_stmt = (
        select(PushNotification)
        .where(
            PushNotification.user_id == int(user_id),
            PushNotification.notification_type == PushNotificationType.EVENT_STATUS_CHANGED,
            PushNotification.category == "event_reminder",
            PushNotification.deleted_at.is_(None),
            PushNotification.delivery_status.in_(
                [PushDeliveryStatus.QUEUED.value, PushDeliveryStatus.SENT.value]
            ),
            PushNotification.payload["action_code"].astext == EVENT_ENTRY_NOTICE_ACTION_CODE,
            PushNotification.payload["event_id"].astext == str(int(event.id)),
        )
        .order_by(PushNotification.id.desc())
        .limit(1)
    )
    existing = (await db.execute(existing_stmt)).scalar_one_or_none()
    if existing is not None:
        if deliver_immediately and existing.scheduled_at is not None:
            payload = existing.payload if isinstance(existing.payload, dict) else {}
            payload["scheduled_reason"] = "payment_completed_immediate_for_proposer"
            existing.payload = payload
            existing.scheduled_at = None
            existing.title = "이벤트 출입 안내가 도착했습니다"
            existing.body = f"{event.title} 출입 안내: {notice}"
            return existing
        return None

    scheduled_at = None if deliver_immediately else event_entry_notice_scheduled_at_utc(event)
    if scheduled_at is not None and scheduled_at <= utc_now_naive():
        scheduled_at = None
    scheduled_reason = (
        "payment_completed_immediate_for_proposer"
        if deliver_immediately
        else "event_start_minus_23h59m"
    )

    return await enqueue_push_notification(
        db,
        user_id=int(user_id),
        notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
        category="event_reminder",
        action_code=EVENT_ENTRY_NOTICE_ACTION_CODE,
        title="이벤트 출입 안내가 도착했습니다",
        body=f"{event.title} 출입 안내: {notice}",
        target_endpoint=f"/api/events/{event.id}/participation",
        target_method="GET",
        target_params={"event_id": event.id},
        payload={
            "event_id": event.id,
            "space_id": event.space_id,
            "action_code": EVENT_ENTRY_NOTICE_ACTION_CODE,
            "entry_method": "별도 안내",
            "entry_notice": notice,
            "scheduled_reason": scheduled_reason,
        },
        scheduled_at=scheduled_at,
    )


async def enqueue_event_entry_notices_for_confirmed_users(
    db: AsyncSession,
    *,
    event: Event,
) -> int:
    entry_space = await load_space_for_entry_notice(db, space_id=event.space_id)
    if not should_send_entry_notice(event, space=entry_space):
        return 0

    user_ids: set[int] = set()
    proposer_user_id: int | None = None
    created_count = 0
    if event.proposer_id:
        proposer_user_id = int(event.proposer_id)
        notification = await enqueue_event_entry_notice_if_needed(
            db,
            event=event,
            user_id=proposer_user_id,
            deliver_immediately=True,
            space=entry_space,
        )
        created_count += 1 if notification is not None else 0

    participant_stmt = select(EventParticipant.user_id).where(
        EventParticipant.event_id == int(event.id),
        EventParticipant.deleted_at.is_(None),
        EventParticipant.application_status != "CANCELLED",
    )
    participant_result = await db.execute(participant_stmt)
    user_ids.update(int(row[0]) for row in participant_result.all())

    for user_id in sorted(user_ids):
        if proposer_user_id is not None and int(user_id) == proposer_user_id:
            continue
        notification = await enqueue_event_entry_notice_if_needed(
            db,
            event=event,
            user_id=user_id,
            space=entry_space,
        )
        if notification is not None:
            created_count += 1
    return created_count


async def cancel_scheduled_event_entry_notices(
    db: AsyncSession,
    *,
    event_id: int,
    cancelled_at: datetime,
    user_id: int | None = None,
    reason: str = "CANCELLED_EVENT",
) -> int:
    conditions = [
        PushNotification.notification_type == PushNotificationType.EVENT_STATUS_CHANGED,
        PushNotification.category == "event_reminder",
        PushNotification.delivery_status == PushDeliveryStatus.QUEUED.value,
        PushNotification.deleted_at.is_(None),
        PushNotification.payload["action_code"].astext == EVENT_ENTRY_NOTICE_ACTION_CODE,
        PushNotification.payload["event_id"].astext == str(int(event_id)),
    ]
    if user_id is not None:
        conditions.append(PushNotification.user_id == int(user_id))

    result = await db.execute(select(PushNotification).where(*conditions))
    notifications = list(result.scalars().all())
    for notification in notifications:
        notification.deleted_at = cancelled_at
        notification.last_error = reason
    return len(notifications)
