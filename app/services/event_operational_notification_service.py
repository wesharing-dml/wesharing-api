from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.events import Event
from app.models.push_notifications import PushNotification
from app.models.spaces import Space
from app.schemas.notifications import PushNotificationType
from app.i18n.messages import translate, translations
from app.services.push_notification_service import enqueue_push_notification

ACTION_EVENT_AUTO_APPROVED = "EVENT_AUTO_APPROVED"
ACTION_EVENT_PAYMENT_COMPLETED = "EVENT_PAYMENT_COMPLETED"
ACTION_SPACE_USAGE_COMPLETED_REVIEW_READY = "SPACE_USAGE_COMPLETED_REVIEW_READY"
ACTION_SPACE_USAGE_COMPLETION_SUPPLEMENT_REQUIRED = "SPACE_USAGE_COMPLETION_SUPPLEMENT_REQUIRED"
ACTION_SPACE_USAGE_COMPLETION_ADDITIONAL_REVIEW_REQUIRED = "SPACE_USAGE_COMPLETION_ADDITIONAL_REVIEW_REQUIRED"
ACTION_SPACE_USAGE_COMPLETION_SUPPLEMENT_SUBMITTED = "SPACE_USAGE_COMPLETION_SUPPLEMENT_SUBMITTED"
ACTION_PARTICIPANT_CHECKED_OUT = "PARTICIPANT_CHECKED_OUT"


def _owner_user_id(space: Space | None) -> int | None:
    if space is None:
        return None
    raw_owner_id = str(getattr(space, "owner_id", "") or "").strip()
    if raw_owner_id.startswith("u_"):
        raw_owner_id = raw_owner_id[2:]
    if not raw_owner_id.isdigit():
        return None
    return int(raw_owner_id)


async def _load_space(db: AsyncSession, event: Event) -> Space | None:
    space = event.__dict__.get("space")
    if space is not None:
        return space
    result = await db.execute(
        select(Space).where(
            Space.id == int(event.space_id),
            Space.deleted_at.is_(None),
        )
    )
    return result.scalar_one_or_none()


async def _has_event_action_notification(
    db: AsyncSession,
    *,
    user_id: int,
    event_id: int,
    action_code: str,
    dedupe_payload_key: str | None = None,
    dedupe_payload_value: object | None = None,
) -> bool:
    conditions = [
        PushNotification.user_id == int(user_id),
        PushNotification.deleted_at.is_(None),
        PushNotification.payload["event_id"].astext == str(int(event_id)),
        PushNotification.payload["action_code"].astext == action_code,
    ]
    if dedupe_payload_key:
        conditions.append(PushNotification.payload[dedupe_payload_key].astext == str(dedupe_payload_value))

    result = await db.execute(
        select(PushNotification.id)
        .where(*conditions)
        .limit(1)
    )
    return result.first() is not None


async def _has_event_notice_notification(
    db: AsyncSession,
    *,
    user_id: int,
    event_id: int,
    notification_code: str,
    recipient_role: str,
) -> bool:
    result = await db.execute(
        select(PushNotification.id)
        .where(
            PushNotification.user_id == int(user_id),
            PushNotification.deleted_at.is_(None),
            PushNotification.payload["event_id"].astext == str(int(event_id)),
            PushNotification.payload["notification_code"].astext == notification_code,
            PushNotification.payload["recipient_role"].astext == recipient_role,
        )
        .limit(1)
    )
    return result.first() is not None


async def _enqueue_once(
    db: AsyncSession,
    *,
    user_id: int,
    event: Event,
    action_code: str,
    notification_type: PushNotificationType,
    category: str,
    title: str,
    body: str,
    title_i18n: dict[str, str] | None = None,
    body_i18n: dict[str, str] | None = None,
    target_endpoint: str | None,
    target_method: str = "GET",
    target_params: dict | None = None,
    payload: dict | None = None,
    dedupe_payload_key: str | None = None,
    dedupe_payload_value: object | None = None,
) -> PushNotification | None:
    if await _has_event_action_notification(
        db,
        user_id=user_id,
        event_id=int(event.id),
        action_code=action_code,
        dedupe_payload_key=dedupe_payload_key,
        dedupe_payload_value=dedupe_payload_value,
    ):
        return None
    return await enqueue_push_notification(
        db,
        user_id=int(user_id),
        notification_type=notification_type,
        category=category,
        action_code=action_code,
        title=title,
        body=body,
        title_i18n=title_i18n,
        body_i18n=body_i18n,
        target_endpoint=target_endpoint,
        target_method=target_method,
        target_params=target_params,
        payload={
            "event_id": int(event.id),
            "space_id": int(event.space_id),
            "action_code": action_code,
            **(payload or {}),
        },
    )


async def enqueue_event_auto_approved_notifications(db: AsyncSession, *, event: Event, space: Space | None = None) -> int:
    if event.status != "risk_completed":
        return 0
    if str(event.proposal_check_status or "").upper() != "AUTO_PASS":
        return 0

    created = 0
    if event.proposer_id:
        notification = await _enqueue_once(
            db,
            user_id=int(event.proposer_id),
            event=event,
            action_code=ACTION_EVENT_AUTO_APPROVED,
            notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
            category="normal",
            title=translate("notification.event_auto_approved.title"),
            body=translate("notification.event_auto_approved.body", event_title=event.title),
            title_i18n=translations("notification.event_auto_approved.title"),
            body_i18n=translations("notification.event_auto_approved.body", event_title=event.title),
            target_endpoint=f"/api/events/{event.id}/participation",
            target_method="GET",
            target_params={"event_id": int(event.id)},
            payload={
                "lifecycle_status": event.lifecycle_status,
                "event_status": event.status,
                "proposal_check_status": event.proposal_check_status,
            },
        )
        created += 1 if notification is not None else 0

    space = space or await _load_space(db, event)
    owner_id = _owner_user_id(space)
    if owner_id is None or owner_id == event.proposer_id:
        return created

    if await _has_event_notice_notification(
        db,
        user_id=owner_id,
        event_id=int(event.id),
        notification_code=ACTION_EVENT_AUTO_APPROVED,
        recipient_role="space_owner",
    ):
        return created

    notification = await enqueue_push_notification(
        db,
        user_id=owner_id,
        notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
        category="normal",
        title=translate("notification.event_auto_approved.title"),
        body=translate("notification.event_auto_approved.body", event_title=event.title),
        title_i18n=translations("notification.event_auto_approved.title"),
        body_i18n=translations("notification.event_auto_approved.body", event_title=event.title),
        target_endpoint=None,
        target_method="GET",
        target_params=None,
        payload={
            "event_id": int(event.id),
            "space_id": int(event.space_id),
            "notification_code": ACTION_EVENT_AUTO_APPROVED,
            "recipient_role": "space_owner",
            "navigation_disabled": True,
            "lifecycle_status": event.lifecycle_status,
            "event_status": event.status,
            "proposal_check_status": event.proposal_check_status,
        },
    )
    created += 1 if notification is not None else 0
    return created


async def enqueue_event_payment_completed_notification(db: AsyncSession, *, event: Event, payment_id: int | None = None) -> PushNotification | None:
    if not event.proposer_id:
        return None
    return await _enqueue_once(
        db,
        user_id=int(event.proposer_id),
        event=event,
        action_code=ACTION_EVENT_PAYMENT_COMPLETED,
        notification_type=PushNotificationType.BOOKING_STATUS_CHANGED,
        category="payment_booking",
        title=translate("notification.event_payment_completed.title"),
        body=translate("notification.event_payment_completed.body", event_title=event.title),
        title_i18n=translations("notification.event_payment_completed.title"),
        body_i18n=translations("notification.event_payment_completed.body", event_title=event.title),
        target_endpoint=f"/api/payments/events/{event.id}",
        target_method="GET",
        target_params={"event_id": int(event.id), "payment_id": payment_id},
        payload={
            "payment_id": payment_id,
            "lifecycle_status": event.lifecycle_status,
        },
    )


async def enqueue_space_usage_completed_review_notifications(
    db: AsyncSession,
    *,
    event: Event,
    review_user_id: int | None = None,
    review_id: int | None = None,
) -> int:
    space = await _load_space(db, event)
    recipient_ids: set[int] = set()
    owner_id = _owner_user_id(space)
    if owner_id is not None:
        recipient_ids.add(owner_id)
    if event.proposer_id is not None:
        recipient_ids.add(int(event.proposer_id))
    if review_user_id is not None:
        recipient_ids.discard(int(review_user_id))

    created = 0
    for user_id in sorted(recipient_ids):
        notification = await _enqueue_once(
            db,
            user_id=user_id,
            event=event,
            action_code=ACTION_SPACE_USAGE_COMPLETED_REVIEW_READY,
            notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
            category="evidence_package_submission",
            title=translate("notification.space_usage_completed_review_ready.title"),
            body=translate("notification.space_usage_completed_review_ready.body", event_title=event.title),
            title_i18n=translations("notification.space_usage_completed_review_ready.title"),
            body_i18n=translations("notification.space_usage_completed_review_ready.body", event_title=event.title),
            target_endpoint=f"/api/events/{event.id}/completion-review",
            target_method="GET",
            target_params={
                "event_id": int(event.id),
                "proposer_id": int(event.proposer_id) if event.proposer_id is not None else None,
                "review_id": review_id,
            },
            payload={
                "review_id": review_id,
                "review_user_id": review_user_id,
                "event_id": int(event.id),
                "proposer_id": int(event.proposer_id) if event.proposer_id is not None else None,
                "lifecycle_status": event.lifecycle_status,
                "completion_review_endpoint": f"/api/events/{event.id}/completion-review",
                "review_summary_endpoint": f"/api/events/{event.id}/review-summary",
            },
        )
        created += 1 if notification is not None else 0
    return created


async def enqueue_space_usage_completion_review_result_notification(
    db: AsyncSession,
    *,
    event: Event,
    decision: str,
    comment: str | None = None,
    reviewer_user_id: int | None = None,
) -> PushNotification | None:
    if not event.proposer_id:
        return None

    normalized_decision = str(decision or "").strip().upper()
    if normalized_decision == "FACT_MATCHED":
        return None

    action_code_by_decision = {
        "SUPPLEMENT_REQUIRED": ACTION_SPACE_USAGE_COMPLETION_SUPPLEMENT_REQUIRED,
        "ADDITIONAL_REVIEW_REQUIRED": ACTION_SPACE_USAGE_COMPLETION_ADDITIONAL_REVIEW_REQUIRED,
    }
    action_code = action_code_by_decision.get(normalized_decision)
    if action_code is None:
        return None

    return await _enqueue_once(
        db,
        user_id=int(event.proposer_id),
        event=event,
        action_code=action_code,
        notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
        category="evidence_package_submission",
        title=translate(f"notification.{action_code.lower()}.title"),
        body=translate(f"notification.{action_code.lower()}.body", event_title=event.title),
        title_i18n=translations(f"notification.{action_code.lower()}.title"),
        body_i18n=translations(f"notification.{action_code.lower()}.body", event_title=event.title),
        target_endpoint=f"/api/events/{event.id}/completion-review",
        target_method="GET",
        target_params={
            "event_id": int(event.id),
            "proposer_id": int(event.proposer_id),
        },
        payload={
            "decision": normalized_decision,
            "comment": comment,
            "reviewer_user_id": reviewer_user_id,
            "lifecycle_status": event.lifecycle_status,
            "completion_review_endpoint": f"/api/events/{event.id}/completion-review",
        },
        dedupe_payload_key="decision",
        dedupe_payload_value=normalized_decision,
    )


async def enqueue_space_usage_completion_supplement_submitted_notification(
    db: AsyncSession,
    *,
    event: Event,
    review_user_id: int,
    review_id: int | None = None,
    supplement_decision: str | None = None,
    supplement_comment: str | None = None,
) -> PushNotification | None:
    if not event.proposer_id:
        return None
    if int(event.proposer_id) != int(review_user_id):
        return None

    space = await _load_space(db, event)
    owner_id = _owner_user_id(space)
    if owner_id is None or owner_id == int(review_user_id):
        return None

    action_code = ACTION_SPACE_USAGE_COMPLETION_SUPPLEMENT_SUBMITTED
    submitted_at = datetime.utcnow().isoformat()
    return await enqueue_push_notification(
        db,
        user_id=owner_id,
        notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
        category="evidence_package_submission",
        action_code=action_code,
        title=translate("notification.space_usage_completion_supplement_submitted.title"),
        body=translate("notification.space_usage_completion_supplement_submitted.body", event_title=event.title),
        title_i18n=translations("notification.space_usage_completion_supplement_submitted.title"),
        body_i18n=translations("notification.space_usage_completion_supplement_submitted.body", event_title=event.title),
        target_endpoint=f"/api/events/{event.id}/completion-review",
        target_method="GET",
        target_params={
            "event_id": int(event.id),
            "proposer_id": int(event.proposer_id),
            "review_id": review_id,
        },
        payload={
            "event_id": int(event.id),
            "space_id": int(event.space_id),
            "action_code": action_code,
            "review_id": review_id,
            "review_user_id": int(review_user_id),
            "proposer_id": int(event.proposer_id),
            "supplement_decision": supplement_decision,
            "supplement_comment": supplement_comment,
            "supplement_submitted_at": submitted_at,
            "lifecycle_status": event.lifecycle_status,
            "completion_review_endpoint": f"/api/events/{event.id}/completion-review",
            "review_summary_endpoint": f"/api/events/{event.id}/review-summary",
        },
    )


async def enqueue_participant_checked_out_notification(
    db: AsyncSession,
    *,
    event: Event,
    checkout_user_id: int,
    attendance_log_id: int | None = None,
    checkout_source: str,
) -> PushNotification | None:
    if not event.proposer_id:
        return None
    if int(event.proposer_id) == int(checkout_user_id):
        return None
    return await _enqueue_once(
        db,
        user_id=int(event.proposer_id),
        event=event,
        action_code=ACTION_PARTICIPANT_CHECKED_OUT,
        notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
        category="event_reminder",
        title=translate("notification.participant_checked_out.title"),
        body=translate("notification.participant_checked_out.body", event_title=event.title),
        title_i18n=translations("notification.participant_checked_out.title"),
        body_i18n=translations("notification.participant_checked_out.body", event_title=event.title),
        target_endpoint=f"/api/events/{event.id}/runtime/host-dashboard",
        target_method="GET",
        target_params={"event_id": int(event.id), "participant_user_id": int(checkout_user_id)},
        payload={
            "participant_user_id": int(checkout_user_id),
            "attendance_log_id": attendance_log_id,
            "checkout_source": checkout_source,
            "lifecycle_status": event.lifecycle_status,
        },
        dedupe_payload_key="participant_user_id",
        dedupe_payload_value=int(checkout_user_id),
    )
