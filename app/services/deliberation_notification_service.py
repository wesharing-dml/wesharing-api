from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.i18n.messages import translate, translations
from app.models.event_deliberation_peer_opinions import EventDeliberationPeerOpinion
from app.models.event_deliberations import EventDeliberation
from app.models.event_reviews import EventReview
from app.models.events import Event
from app.models.push_notifications import PushNotification
from app.schemas.notifications import PushNotificationType
from app.services.push_notification_service import enqueue_push_notification


def _approval_context_copy(deliberation: EventDeliberation) -> dict[str, Any]:
    return dict(deliberation.approval_context) if isinstance(deliberation.approval_context, dict) else {}


def _active_action_notification_filter() -> Any:
    return or_(
        PushNotification.payload["action_completed"].astext.is_(None),
        PushNotification.payload["action_completed"].astext != "true",
    )


async def _load_event(session: AsyncSession, deliberation: EventDeliberation) -> Event | None:
    event = getattr(deliberation, "event", None)
    if event is not None and "space" in event.__dict__:
        return event
    result = await session.execute(
        select(Event)
        .where(Event.id == deliberation.event_id, Event.deleted_at.is_(None))
        .options(selectinload(Event.space))
    )
    return result.scalar_one_or_none()


def _event_space_owner_user_id(event: Event | None) -> int | None:
    space = getattr(event, "space", None)
    raw_owner_id = str(getattr(space, "owner_id", "") or "").strip()
    if raw_owner_id.startswith("u_"):
        raw_owner_id = raw_owner_id[2:]
    if raw_owner_id.isdigit():
        return int(raw_owner_id)
    return None


async def _has_proposer_space_review(session: AsyncSession, *, event_id: int, proposer_id: int) -> bool:
    result = await session.execute(
        select(EventReview.id)
        .where(
            EventReview.event_id == event_id,
            EventReview.user_id == proposer_id,
            EventReview.deleted_at.is_(None),
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def _has_peer_evidence_review_request(
    session: AsyncSession,
    *,
    deliberation_id: int,
    selected_option: str,
) -> bool:
    result = await session.execute(
        select(PushNotification.id)
        .where(
            PushNotification.deleted_at.is_(None),
            PushNotification.category == "evidence_package_submission",
            PushNotification.target_endpoint == f"/api/deliberations/{deliberation_id}/peer-evidence-review",
            PushNotification.payload["action_code"].astext == "PEER_EVIDENCE_REVIEW_REQUEST",
            PushNotification.payload["selected_option"].astext == selected_option,
            _active_action_notification_filter(),
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def enqueue_peer_evidence_review_requests_if_ready(
    session: AsyncSession,
    *,
    deliberation: EventDeliberation,
    trigger: str,
) -> dict[str, Any]:
    approval_context = _approval_context_copy(deliberation)
    selected = approval_context.get("selected_option") if isinstance(approval_context.get("selected_option"), dict) else {}
    selected_option = selected.get("option") if isinstance(selected.get("option"), str) else None
    if not selected_option:
        return {"sent": 0, "skipped_reason": "selected_option_missing"}

    sent_state = (
        approval_context.get("peer_evidence_review_requested")
        if isinstance(approval_context.get("peer_evidence_review_requested"), dict)
        else {}
    )
    if sent_state.get("option") == selected_option:
        return {"sent": 0, "skipped_reason": "already_sent_for_option", "selected_option": selected_option}
    if await _has_peer_evidence_review_request(
        session,
        deliberation_id=deliberation.id,
        selected_option=selected_option,
    ):
        approval_context["peer_evidence_review_requested"] = {
            "option": selected_option,
            "notified_at": datetime.utcnow().isoformat(),
            "trigger": "existing_notification_detected",
        }
        deliberation.approval_context = approval_context
        return {"sent": 0, "skipped_reason": "existing_notification_detected", "selected_option": selected_option}

    event = await _load_event(session, deliberation)
    if event is None:
        return {"sent": 0, "skipped_reason": "event_missing", "selected_option": selected_option}

    if not await _has_proposer_space_review(session, event_id=event.id, proposer_id=deliberation.proposer_id):
        return {"sent": 0, "skipped_reason": "proposer_space_review_pending", "selected_option": selected_option}

    peer_result = await session.execute(
        select(EventDeliberationPeerOpinion.peer_user_id).where(
            EventDeliberationPeerOpinion.deliberation_id == deliberation.id,
            EventDeliberationPeerOpinion.deleted_at.is_(None),
        )
    )
    excluded_user_ids = {int(deliberation.proposer_id)}
    owner_id = _event_space_owner_user_id(event)
    if owner_id is not None:
        excluded_user_ids.add(owner_id)
    peer_user_ids = sorted({int(row[0]) for row in peer_result.all()} - excluded_user_ids)
    for peer_user_id in peer_user_ids:
        await enqueue_push_notification(
            session,
            user_id=peer_user_id,
            notification_type=PushNotificationType.DELIBERATION_REQUESTED,
            category="evidence_package_submission",
            action_code="PEER_EVIDENCE_REVIEW_REQUEST",
            title=translate("notification.peer_evidence_review_request.title"),
            body=translate("notification.peer_evidence_review_request.body", event_title=event.title),
            title_i18n=translations("notification.peer_evidence_review_request.title"),
            body_i18n=translations("notification.peer_evidence_review_request.body", event_title=event.title),
            target_endpoint=f"/api/deliberations/{deliberation.id}/peer-evidence-review",
            target_method="GET",
            target_params={"deliberation_id": deliberation.id},
            payload={
                "event_id": deliberation.event_id,
                "deliberation_id": deliberation.id,
                "space_id": event.space_id,
                "kind": "evidence_review",
                "source": "proposer_space_review_submitted",
                "selected_option": selected_option,
            },
        )

    approval_context["peer_evidence_review_requested"] = {
        "option": selected_option,
        "notified_at": datetime.utcnow().isoformat(),
        "trigger": trigger,
    }
    deliberation.approval_context = approval_context
    return {"sent": len(peer_user_ids), "selected_option": selected_option}
