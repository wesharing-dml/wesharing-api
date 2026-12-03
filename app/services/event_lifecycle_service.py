from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_deliberations import EventDeliberation
from app.models.event_participants import EventParticipant
from app.models.push_notifications import PushNotification
from app.models.events import Event
from app.schemas.notifications import PushNotificationType
from app.services.event_operational_notification_service import enqueue_participant_checked_out_notification
from app.services.push_notification_service import enqueue_push_notification
from app.services.moderation_core import policy_lock
from app.services.role_adjustment_nudge_service import evaluate_role_adjustment_nudges_for_event
from app.services.rule_change_apind_service import submit_rule_change_signal_for_event
from app.utils.timezone_utils import event_window_from_legacy_kst, utc_now_naive

logger = logging.getLogger(__name__)

EVENT_LIFECYCLE_POLICY_UNDER_REVIEW = "UNDER_REVIEW"
EVENT_LIFECYCLE_PROPOSED = "PROPOSED"
EVENT_LIFECYCLE_LIGHT_DELIBERATION_REQUIRED = "LIGHT_DELIBERATION_REQUIRED"
EVENT_LIFECYCLE_GENERAL_DELIBERATION_REQUIRED = "GENERAL_DELIBERATION_REQUIRED"
EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS = "DELIBERATION_IN_PROGRESS"
EVENT_LIFECYCLE_APPROVED = "APPROVED"
EVENT_LIFECYCLE_PAYMENT_PENDING = "PAYMENT_PENDING"
EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS = "PAYMENT_IN_PROGRESS"
EVENT_LIFECYCLE_PAYMENT_COMPLETED = "PAYMENT_COMPLETED"
EVENT_LIFECYCLE_EXPIRED_UNPAID = "EXPIRED_UNPAID"
EVENT_LIFECYCLE_EVENT_IN_PROGRESS = "EVENT_IN_PROGRESS"
EVENT_LIFECYCLE_EVENT_COMPLETED = "EVENT_COMPLETED"
EVENT_LIFECYCLE_CANCELLED = "CANCELLED"
EVENT_LIFECYCLE_REJECTED = "REJECTED"
EVENT_LIFECYCLE_FAILED = "FAILED"


def set_event_lifecycle_from_policy_status(event: Event) -> None:
    policy_status = (event.status or "").strip()
    if policy_status == "risk_pending":
        event.lifecycle_status = EVENT_LIFECYCLE_POLICY_UNDER_REVIEW
    elif policy_status == "risk_completed":
        # 승인 완료 상태는 결제/운영 단계로 진입하기 전 기본값을 PAYMENT_PENDING으로 둔다.
        if event.lifecycle_status not in {
            EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS,
            EVENT_LIFECYCLE_PAYMENT_COMPLETED,
            EVENT_LIFECYCLE_EXPIRED_UNPAID,
            EVENT_LIFECYCLE_EVENT_IN_PROGRESS,
            EVENT_LIFECYCLE_EVENT_COMPLETED,
            EVENT_LIFECYCLE_CANCELLED,
            EVENT_LIFECYCLE_REJECTED,
            EVENT_LIFECYCLE_FAILED,
        }:
            event.lifecycle_status = EVENT_LIFECYCLE_PAYMENT_PENDING
    elif policy_status == "light_deliberation_required":
        event.lifecycle_status = EVENT_LIFECYCLE_LIGHT_DELIBERATION_REQUIRED
    elif policy_status == "need_deliberation":
        event.lifecycle_status = EVENT_LIFECYCLE_GENERAL_DELIBERATION_REQUIRED
    elif policy_status == "deliberation_requested":
        event.lifecycle_status = EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS
    elif not event.lifecycle_status:
        event.lifecycle_status = EVENT_LIFECYCLE_PROPOSED


def _parse_event_datetime_window(event: Event) -> tuple[datetime, datetime] | None:
    """이벤트 시작/종료 시각을 UTC naive datetime으로 계산한다."""
    if event.activity_start_at and event.activity_end_at:
        return event.activity_start_at, event.activity_end_at
    return event_window_from_legacy_kst(
        event.activity_date,
        event.start_time,
        event.activity_end_date,
        event.end_time,
    )


async def _has_event_started_notification(db: AsyncSession, event_id: int) -> bool:
    stmt = (
        select(PushNotification.id)
        .where(
            PushNotification.deleted_at.is_(None),
            PushNotification.payload["event_id"].astext == str(event_id),
            or_(
                PushNotification.payload["action_code"].astext == "EVENT_CHECKIN_HOST",
                PushNotification.payload["action_code"].astext == "EVENT_CHECKIN_REQUIRED",
            ),
        )
        .limit(1)
    )
    return (await db.execute(stmt)).first() is not None


async def _has_event_action_notification(db: AsyncSession, *, event_id: int, user_id: int, action_code: str) -> bool:
    stmt = (
        select(PushNotification.id)
        .where(
            PushNotification.user_id == int(user_id),
            PushNotification.deleted_at.is_(None),
            PushNotification.payload["event_id"].astext == str(int(event_id)),
            PushNotification.payload["action_code"].astext == action_code,
        )
        .limit(1)
    )
    return (await db.execute(stmt)).first() is not None


def _has_event_started(event: Event, *, now: datetime) -> bool:
    window = _parse_event_datetime_window(event)
    if window is None:
        return False
    start_dt, _ = window
    return now >= start_dt


async def _enqueue_event_started_notifications(db: AsyncSession, event: Event, *, now: datetime | None = None) -> None:
    now = now or utc_now_naive()
    if not _has_event_started(event, now=now):
        logger.info(
            "Skip event started notification before start time: event_id=%s now=%s",
            event.id,
            now.isoformat(),
        )
        return
    if await _has_event_started_notification(db, int(event.id)):
        return

    # 시작 알림은 체크인/운영 대시보드 액션이므로 이벤트 제안자(호스트)에게만 보낸다.
    # 공간 제공자는 이용 완료/검수 플로우에서 별도 알림을 받는다.
    operator_user_ids: set[int] = set()
    if event.proposer_id:
        operator_user_ids.add(int(event.proposer_id))

    for operator_user_id in sorted(operator_user_ids):
        await enqueue_push_notification(
            db,
            user_id=operator_user_id,
            notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
            category="event_reminder",
            action_code="EVENT_CHECKIN_HOST",
            title="이벤트가 시작되었습니다",
            body=f"{event.title} 체크인 현황을 확인해 주세요.",
            target_endpoint=f"/api/events/{event.id}/runtime/host-dashboard",
            target_method="GET",
            target_params={"event_id": event.id},
            payload={
                "event_id": event.id,
                "lifecycle_status": EVENT_LIFECYCLE_EVENT_IN_PROGRESS,
                "action_code": "EVENT_CHECKIN_HOST",
                "qr_endpoint": f"/api/events/{event.id}/runtime/qr-code",
                "qr_method": "GET",
                "runtime_status_endpoint": f"/api/events/{event.id}/runtime/host-dashboard",
            },
        )

    participant_stmt = select(EventParticipant.user_id).where(
        EventParticipant.event_id == event.id,
        EventParticipant.deleted_at.is_(None),
        EventParticipant.application_status != "CANCELLED",
    )
    participant_result = await db.execute(participant_stmt)
    participant_user_ids = sorted({int(row[0]) for row in participant_result.all()})
    for participant_user_id in participant_user_ids:
        if participant_user_id in operator_user_ids:
            continue
        await enqueue_push_notification(
            db,
            user_id=participant_user_id,
            notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
            category="event_reminder",
            action_code="EVENT_CHECKIN_REQUIRED",
            title="이벤트가 시작되었습니다",
            body=f"{event.title} 이용 시간이 시작되었습니다. 체크인을 진행해 주세요.",
            target_endpoint=f"/api/events/{event.id}/runtime/status",
            target_method="GET",
            target_params={"event_id": event.id},
            payload={
                "event_id": event.id,
                "lifecycle_status": EVENT_LIFECYCLE_EVENT_IN_PROGRESS,
                "action_code": "EVENT_CHECKIN_REQUIRED",
                "checkin_scan_endpoint": "/api/events/runtime/qr-checkin",
                "runtime_status_endpoint": f"/api/events/{event.id}/runtime/status",
            },
        )


async def _enqueue_event_completed_notifications(db: AsyncSession, event: Event) -> None:
    proposer_user_id = int(event.proposer_id) if event.proposer_id else None
    participant_stmt = select(EventParticipant.user_id).where(
        EventParticipant.event_id == event.id,
        EventParticipant.deleted_at.is_(None),
        EventParticipant.application_status != "CANCELLED",
    )
    participant_result = await db.execute(participant_stmt)
    participant_user_ids = sorted({int(row[0]) for row in participant_result.all()})

    attended_ids = set()
    if event.early_ended_at is not None:
        attendance_stmt = select(EventAttendanceLog.user_id).where(
            EventAttendanceLog.event_id == event.id,
            EventAttendanceLog.deleted_at.is_(None),
            EventAttendanceLog.source != "REVIEW_SUBMISSION",
        )
        attended_ids = set((await db.execute(attendance_stmt)).scalars())

    for participant_user_id in sorted(set(participant_user_ids) | attended_ids):
        if proposer_user_id is not None and participant_user_id == proposer_user_id:
            continue
        needs_review = event.early_ended_at is None or participant_user_id in attended_ids
        action = "EVENT_REVIEW_REQUIRED" if needs_review else "EVENT_ENDED_EARLY"
        if await _has_event_action_notification(
            db, event_id=int(event.id), user_id=participant_user_id, action_code=action,
        ):
            continue
        if not needs_review:
            await enqueue_push_notification(
                db, user_id=participant_user_id,
                notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
                category="normal", action_code=action,
                title="이벤트가 조기 종료되었습니다",
                body=f"{event.title} 이벤트가 조기 종료되었습니다.",
                title_i18n={"ko": "이벤트가 조기 종료되었습니다", "en": "Event ended early"},
                body_i18n={"ko": f"{event.title} 이벤트가 조기 종료되었습니다.", "en": f"{event.title} ended early."},
                target_endpoint=f"/api/events/{event.id}",
                target_params={"event_id": event.id},
                payload={"event_id": event.id, "lifecycle_status": EVENT_LIFECYCLE_EVENT_COMPLETED},
            )
            continue
        await enqueue_push_notification(
            db,
            user_id=participant_user_id,
            notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
            category="normal",
            action_code="EVENT_REVIEW_REQUIRED",
            title="이벤트가 종료되었습니다",
            body=f"{event.title}이 종료되었습니다. 전체 평가를 남겨주세요!",
            target_endpoint=f"/api/events/{event.id}/review",
            target_method="POST",
            target_params={"event_id": event.id, "proposer_id": event.proposer_id},
            payload={
                "event_id": event.id,
                "proposer_id": event.proposer_id,
                "lifecycle_status": EVENT_LIFECYCLE_EVENT_COMPLETED,
                "action_code": "EVENT_REVIEW_REQUIRED",
                "review_summary_endpoint": f"/api/events/{event.id}/review-summary",
            },
        )

    if proposer_user_id is not None:
        if await _has_event_action_notification(
            db,
            event_id=int(event.id),
            user_id=proposer_user_id,
            action_code="PROPOSER_SPACE_REVIEW_REQUIRED",
        ):
            return
        await enqueue_push_notification(
            db,
            user_id=proposer_user_id,
            notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
            category="normal",
            action_code="PROPOSER_SPACE_REVIEW_REQUIRED",
            title="공간 이용 후기를 작성해 주세요",
            body=f"{event.title}이 종료되었습니다. 공간 이용 및 활동 후기를 작성해 주세요.",
            target_endpoint=f"/api/events/{event.id}/review",
            target_method="POST",
            target_params={"event_id": event.id, "proposer_id": event.proposer_id},
            payload={
                "event_id": event.id,
                "proposer_id": event.proposer_id,
                "lifecycle_status": EVENT_LIFECYCLE_EVENT_COMPLETED,
                "action_code": "EVENT_REVIEW_REQUIRED",
                "review_summary_endpoint": f"/api/events/{event.id}/review-summary",
                "review_role": "PROPOSER",
            },
        )


async def _auto_checkout_open_attendances(db: AsyncSession, event: Event, *, now: datetime) -> int:
    result = await db.execute(
        select(EventAttendanceLog).where(
            EventAttendanceLog.event_id == int(event.id),
            EventAttendanceLog.status == "CHECKED_IN",
            EventAttendanceLog.checked_out_at.is_(None),
            EventAttendanceLog.deleted_at.is_(None),
        )
    )
    attendance_logs = list(result.scalars().all())
    auto_checked_out = 0
    for attendance in attendance_logs:
        metadata = dict(attendance.metadata_json) if isinstance(attendance.metadata_json, dict) else {}
        checkout = metadata.get("checkout") if isinstance(metadata.get("checkout"), dict) else {}
        checkout.update(
            {
                "submitted_by_user_id": None,
                "submitted_by_role": "AUTO",
                "auto_checkout": True,
                "auto_checkout_reason": "EARLY_EVENT_END" if event.early_ended_at is not None else "EVENT_ENDED",
                "checked_at": now.isoformat(),
            }
        )
        metadata["checkout"] = checkout
        attendance.metadata_json = metadata
        attendance.status = "CHECKED_OUT"
        attendance.checked_out_at = now
        await enqueue_participant_checked_out_notification(
            db,
            event=event,
            checkout_user_id=int(attendance.user_id),
            attendance_log_id=int(attendance.id),
            checkout_source="AUTO_EARLY_EVENT_END" if event.early_ended_at is not None else "AUTO_EVENT_END_PLUS_1H",
        )
        auto_checked_out += 1
    return auto_checked_out


def _condition_consent_expired_at(approval_context: object) -> datetime | None:
    if not isinstance(approval_context, dict):
        return None
    provider_decision = approval_context.get("provider_decision")
    if not isinstance(provider_decision, dict):
        return None
    raw_value = provider_decision.get("condition_consent_expires_at")
    if not isinstance(raw_value, str) or not raw_value.strip():
        return None
    try:
        return datetime.fromisoformat(raw_value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


async def _expire_general_deliberation_condition_consents(db: AsyncSession, *, now: datetime, limit: int) -> int:
    result = await db.execute(
        select(EventDeliberation)
        .where(
            EventDeliberation.deleted_at.is_(None),
            EventDeliberation.status == "PROPOSER_CONDITION_PENDING",
        )
        .options(selectinload(EventDeliberation.event).selectinload(Event.space))
        .limit(max(1, int(limit)))
    )
    expired_count = 0
    for deliberation in result.scalars().all():
        expires_at = _condition_consent_expired_at(deliberation.approval_context)
        event = deliberation.event
        if expires_at is None or now < expires_at or event is None or event.space is None:
            continue
        approval_context = dict(deliberation.approval_context) if isinstance(deliberation.approval_context, dict) else {}
        approval_context["final_result"] = {
            "outcome": "WITHDRAWN",
            "reason": "CONDITION_CONSENT_EXPIRED",
            "finalized_at": now.isoformat(),
        }
        deliberation.approval_context = approval_context
        deliberation.status = "CANCELLED"
        deliberation.completed_at = now
        event.status = "cancelled"
        event.lifecycle_status = EVENT_LIFECYCLE_CANCELLED

        owner_raw = str(event.space.owner_id or "").removeprefix("u_")
        recipient_ids = {int(deliberation.proposer_id)}
        if owner_raw.isdigit():
            recipient_ids.add(int(owner_raw))
        for user_id in sorted(recipient_ids):
            await enqueue_push_notification(
                db,
                user_id=user_id,
                notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
                category="issue_rule_adjustment",
                action_code="GENERAL_DELIBERATION_FINALIZED",
                title="함께조정 결과가 확정되었습니다",
                body=f"{event.title} 이벤트는 조건 동의 기한 만료로 철회되었습니다.",
                target_endpoint=f"/api/deliberations/{deliberation.id}",
                target_method="GET",
                target_params={"deliberation_id": deliberation.id, "event_id": event.id},
                payload={
                    "kind": "general_deliberation",
                    "deliberation_id": deliberation.id,
                    "event_id": event.id,
                    "space_id": event.space_id,
                    "action_code": "GENERAL_DELIBERATION_FINALIZED",
                },
            )
        expired_count += 1
    return expired_count


async def complete_event_early(db: AsyncSession, event: Event, *, now: datetime) -> None:
    event.lifecycle_status = EVENT_LIFECYCLE_EVENT_COMPLETED
    event.early_ended_at = now
    await _auto_checkout_open_attendances(db, event, now=now)
    await _enqueue_event_completed_notifications(db, event)


async def apply_scheduled_event_open_close(
    db: AsyncSession,
    *,
    now_dt: datetime | None = None,
    limit: int = 1000,
) -> dict[str, int]:
    """
    결제 완료된 이벤트를 일정 기준으로 IN_PROGRESS/COMPLETED 상태로 자동 전환한다.
    - (PAYMENT_PENDING | PAYMENT_IN_PROGRESS) + now >= end => EXPIRED_UNPAID
    - PAYMENT_COMPLETED + start <= now < end  => EVENT_IN_PROGRESS
    - (PAYMENT_COMPLETED | EVENT_IN_PROGRESS) + now >= end => EVENT_COMPLETED
    """
    now = now_dt or utc_now_naive()
    target_statuses = {
        EVENT_LIFECYCLE_PAYMENT_PENDING,
        EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS,
        EVENT_LIFECYCLE_PAYMENT_COMPLETED,
        EVENT_LIFECYCLE_EVENT_IN_PROGRESS,
        EVENT_LIFECYCLE_EVENT_COMPLETED,
    }

    stmt = (
        select(Event)
        .where(
            Event.deleted_at.is_(None),
            Event.lifecycle_status.in_(target_statuses),
            Event.early_ended_at.is_(None),
        )
        .limit(max(1, int(limit)))
    )
    result = await db.execute(stmt)
    events = list(result.scalars().all())
    condition_consent_expired = await _expire_general_deliberation_condition_consents(db, now=now, limit=limit)

    in_progress = 0
    started_notified = 0
    completed = 0
    rule_change_signaled = 0
    role_nudged = 0
    expired_unpaid = 0
    auto_checked_out = 0
    skipped = 0

    for event in events:
        window = _parse_event_datetime_window(event)
        if window is None:
            skipped += 1
            continue
        start_dt, end_dt = window

        # Only synchronize work that can overlap with manual closure.
        # Historical completed events never transition to an early end.
        may_start = event.lifecycle_status == EVENT_LIFECYCLE_PAYMENT_COMPLETED and now >= start_dt
        may_end = event.lifecycle_status == EVENT_LIFECYCLE_EVENT_IN_PROGRESS and now >= end_dt
        needs_start_notice = (
            event.lifecycle_status == EVENT_LIFECYCLE_EVENT_IN_PROGRESS and now < end_dt
            and not await _has_event_started_notification(db, int(event.id))
        )
        may_expire = event.lifecycle_status in {EVENT_LIFECYCLE_PAYMENT_PENDING, EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS} and now >= end_dt
        if may_start or may_end or needs_start_notice or may_expire:
            await policy_lock(db)
            await db.refresh(event)
            if event.early_ended_at is not None or event.deleted_at is not None:
                continue
            window = _parse_event_datetime_window(event)
            if window is None:
                continue
            start_dt, end_dt = window

        if event.lifecycle_status in {
            EVENT_LIFECYCLE_PAYMENT_PENDING,
            EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS,
        } and now >= end_dt:
            event.lifecycle_status = EVENT_LIFECYCLE_EXPIRED_UNPAID
            from app.services.space_calendar_service import release_event_occupancy
            await release_event_occupancy(db, int(event.id))
            from app.services.event_cancellation_notice_service import notify_cancellation
            await notify_cancellation(db,event,reason="결제 기한 만료",automatic=True)
            expired_unpaid += 1
            continue

        if event.lifecycle_status == EVENT_LIFECYCLE_PAYMENT_COMPLETED and start_dt <= now < end_dt:
            event.lifecycle_status = EVENT_LIFECYCLE_EVENT_IN_PROGRESS
            await _enqueue_event_started_notifications(db, event, now=now)
            in_progress += 1
            started_notified += 1
            continue

        if event.lifecycle_status == EVENT_LIFECYCLE_EVENT_IN_PROGRESS and now < end_dt:
            if not await _has_event_started_notification(db, int(event.id)):
                await _enqueue_event_started_notifications(db, event, now=now)
                started_notified += 1
            continue

        if event.lifecycle_status in {
            EVENT_LIFECYCLE_PAYMENT_COMPLETED,
            EVENT_LIFECYCLE_EVENT_IN_PROGRESS,
        } and now >= end_dt:
            event.lifecycle_status = EVENT_LIFECYCLE_EVENT_COMPLETED
            auto_checked_out += await _auto_checkout_open_attendances(db, event, now=now)
            await _enqueue_event_completed_notifications(db, event)
            # 종료 시점에 이미 제출된 리뷰가 있다면, 정책 선행 조건을 모두 만족한 경우에만 신호를 전송한다.
            signal_result = await submit_rule_change_signal_for_event(db, int(event.id))
            if signal_result.get("submitted") is True:
                rule_change_signaled += 1
            try:
                nudge_result = await evaluate_role_adjustment_nudges_for_event(db, event)
                role_nudged += int(nudge_result.get("created") or 0)
            except Exception:
                logger.exception("Role adjustment nudge evaluation failed: event_id=%s", event.id)
            completed += 1
            continue

        if event.lifecycle_status == EVENT_LIFECYCLE_EVENT_COMPLETED and now >= end_dt:
            checked_out_count = await _auto_checkout_open_attendances(db, event, now=now)
            auto_checked_out += checked_out_count
            if checked_out_count:
                await _enqueue_event_completed_notifications(db, event)

    return {
        "checked": len(events),
        "in_progress": in_progress,
        "started_notified": started_notified,
        "completed": completed,
        "rule_change_signaled": rule_change_signaled,
        "role_nudged": role_nudged,
        "expired_unpaid": expired_unpaid,
        "auto_checked_out": auto_checked_out,
        "condition_consent_expired": condition_consent_expired,
        "skipped": skipped,
    }
