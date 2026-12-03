from __future__ import annotations

from datetime import datetime, timedelta
import json
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.push_notifications import PushNotification
from app.models.user_push_tokens import UserPushToken
from app.schemas.notifications import PushDeliveryStatus, PushNotificationType
from app.i18n.messages import notification_translations_for_action
from app.services import fcm_service
from app.services.deep_link_service import build_app_deep_link


def push_click_landing() -> dict[str, str]:
    """OS push clicks open the notification inbox; card targets remain intact."""
    return {"push_click_action": "OPEN_NOTIFICATIONS", "landing_screen": "notifications", "landing_endpoint": "/api/notifications/me", "landing_deep_link": build_app_deep_link("notifications")}


async def enqueue_push_notification(
    db: AsyncSession,
    *,
    user_id: int,
    notification_type: PushNotificationType | str,
    category: str = "normal",
    title: str,
    body: str,
    title_i18n: dict[str, str] | None = None,
    body_i18n: dict[str, str] | None = None,
    target_endpoint: str | None = None,
    target_method: str = "GET",
    target_params: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    action_code: str | None = None,
    scheduled_at: datetime | None = None,
) -> PushNotification:
    normalized_payload = dict(payload or {})
    normalized_action_code = action_code or str(normalized_payload.get("action_code") or "").strip() or None
    if title_i18n is None or body_i18n is None:
        inferred_title_i18n, inferred_body_i18n = notification_translations_for_action(
            action_code=normalized_action_code,
            title=title,
            body=body,
            payload=normalized_payload,
            target_params=target_params,
        )
        title_i18n = title_i18n or inferred_title_i18n
        body_i18n = body_i18n or inferred_body_i18n
    if title_i18n:
        normalized_payload["title_i18n"] = title_i18n
    if body_i18n:
        normalized_payload["body_i18n"] = body_i18n
    if normalized_action_code:
        normalized_payload["action_code"] = normalized_action_code

    notification = PushNotification(
        user_id=user_id,
        notification_type=str(notification_type),
        category=category,
        title=title,
        body=body,
        target_endpoint=target_endpoint,
        target_method=target_method,
        target_params=target_params,
        payload=normalized_payload or None,
        delivery_status=PushDeliveryStatus.QUEUED.value,
        scheduled_at=scheduled_at,
    )
    db.add(notification)
    await db.flush()
    return notification


async def dispatch_pending_push_notifications(db: AsyncSession, *, limit: int = 100) -> int:
    stmt = (
        select(PushNotification)
        .where(
            PushNotification.delivery_status == PushDeliveryStatus.QUEUED.value,
            PushNotification.deleted_at.is_(None),
            or_(PushNotification.scheduled_at.is_(None), PushNotification.scheduled_at <= datetime.utcnow()),
        )
        .order_by(PushNotification.created_at.asc(), PushNotification.id.asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    result = await db.execute(stmt)
    notifications = result.scalars().all()

    sent_count = 0
    for notification in notifications:
        tokens_stmt = select(UserPushToken).where(
            UserPushToken.user_id == notification.user_id,
            UserPushToken.is_active.is_(True),
            UserPushToken.deleted_at.is_(None),
        )
        token_result = await db.execute(tokens_stmt)
        token_rows = list(token_result.scalars().all())
        tokens: list[str] = []
        valid_token_rows: list[UserPushToken] = []
        for token_row in token_rows:
            token = (token_row.fcm_token or "").strip()
            if not token:
                token_row.is_active = False
                token_row.last_seen_at = datetime.utcnow()
                continue
            tokens.append(token)
            valid_token_rows.append(token_row)

        notification.send_attempt_count += 1
        send_result = fcm_service.send_multicast_notification(
            tokens=tokens,
            title=notification.title,
            body=notification.body,
            data={
                **push_click_landing(),
                "notification_id": notification.id,
                "notification_type": notification.notification_type,
                "action_code": getattr(notification, "action_code", None),
                "target_endpoint": notification.target_endpoint,
                "target_method": notification.target_method,
                "target_params": notification.target_params or {},
                "title_i18n": (notification.payload or {}).get("title_i18n") if isinstance(notification.payload, dict) else None,
                "body_i18n": (notification.payload or {}).get("body_i18n") if isinstance(notification.payload, dict) else None,
            },
        )
        failures = []
        for item in send_result.get("token_results", []):
            index = item.get("index")
            if item.get("success") or type(index) is not int or not 0 <= index < len(valid_token_rows):
                continue
            token_row = valid_token_rows[index]
            code = item.get("error_code") or "UNKNOWN_ERROR"
            failures.append({"token_id": token_row.id, "code": code})
            if code == "UNREGISTERED" and not send_result.get("dry_run"):
                # A concurrent re-registration must not deactivate a replacement token.
                await db.execute(update(UserPushToken).where(
                    UserPushToken.id == token_row.id, UserPushToken.user_id == notification.user_id,
                    UserPushToken.fcm_token == tokens[index],
                ).values(is_active=False).execution_options(synchronize_session=False))
        error_record = json.dumps({"code": send_result.get("reason") or "UNKNOWN_ERROR",
            "success_count": send_result.get("success_count", 0),
            "failure_count": send_result.get("failure_count", 0), "failed_tokens": failures})
        if send_result.get("success"):
            notification.delivery_status = PushDeliveryStatus.SENT.value
            notification.sent_at = datetime.utcnow()
            notification.last_error = error_record if failures else None
            sent_count += 1
        elif getattr(notification, "action_code", None) == "EVENT_CANCELLED":
            notification.delivery_status = PushDeliveryStatus.QUEUED.value if notification.send_attempt_count < 2 else PushDeliveryStatus.FAILED.value
            notification.scheduled_at = datetime.utcnow() + timedelta(minutes=1) if notification.send_attempt_count < 2 else None
            notification.last_error = error_record
        elif send_result.get("reason") == "FCM_NOT_CONFIGURED":
            # 키가 없는 단계에서는 큐를 유지해 두고 나중에 재시도할 수 있게 둔다.
            notification.last_error = "FCM_NOT_CONFIGURED"
        else:
            notification.delivery_status = PushDeliveryStatus.FAILED.value
            notification.last_error = error_record

    await db.flush()
    return sent_count
