"""Cancellation notice recipients shared by proposer cancellation and refunds."""
from sqlalchemy import text
from app.schemas.notifications import PushNotificationType
from app.services.push_notification_service import enqueue_push_notification


async def notify_cancellation(db, event, *, actor_user_id=None, reason=None, automatic=False):
    recipients = {int(event.proposer_id)}
    if not automatic:
        owner = (await db.execute(text("""select so.service_user_id from spaces s
            join space_owners so on so.id=coalesce(s.space_owner_id,s.owner_id)
            where s.id=:id and so.is_active=true"""), {"id": event.space_id})).scalar_one_or_none()
        if owner is not None: recipients.add(int(owner))
        participants = (await db.execute(text("""select user_id from event_participants
            where event_id=:id and deleted_at is null and application_status='APPROVED'"""), {"id":event.id})).scalars().all()
        recipients.update(int(uid) for uid in participants)
    if actor_user_id is not None: recipients.discard(int(actor_user_id))
    time_label = f"{event.activity_date} {event.start_time}–{event.end_time}"
    body = f"{event.title} · {time_label} · 사유: {reason or '모임 취소'}"
    for uid in sorted(recipients):
        await enqueue_push_notification(db,user_id=uid,notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
            category="normal",action_code="EVENT_CANCELLED",title="모임이 취소되었습니다",
            body=body,
            title_i18n={"ko": "모임이 취소되었습니다", "en": "Event cancelled"},
            body_i18n={"ko": body, "en": f"{event.title} · {time_label} · Reason: {reason or 'Event cancelled'}"},
            target_endpoint="/api/events/me",target_method="GET",target_params={"event_id":event.id},
            payload={"event_id":event.id,"action_code":"EVENT_CANCELLED","lifecycle_status":event.lifecycle_status,
                     "event_title":event.title,"cancel_reason":reason,"automatic":automatic})
