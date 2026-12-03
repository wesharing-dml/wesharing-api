from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event_review_summaries import EventReviewSummaryCache
from app.models.event_reviews import EventReview
from app.models.events import Event
from app.i18n.messages import normalize_locale
from app.services import api_and_d_client
from app.utils.timezone_utils import utc_now_naive

logger = logging.getLogger(__name__)

REVIEW_TYPE_SPACE = "SPACE_REVIEW"
REVIEW_TYPE_EVENT = "EVENT_REVIEW"
RULE_CHANGE_CONTEXT_TAGS = {"noise", "capacity", "food", "alcohol", "operation_start", "operation_end"}
RULE_CHANGE_CONTEXT_DIRECTIONS = {
    "noise": {"too_noisy", "too_restrictive"},
    "capacity": {"too_many", "too_few"},
    "food": {"too_restrictive", "too_permissive"},
    "alcohol": {"too_restrictive", "too_permissive"},
    "operation_start": {"too_early", "too_late"},
    "operation_end": {"too_early", "too_late"},
}


def _rule_change_contexts_from_response(body: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize the per-review analysis contract returned by APIND.

    The public contract is ``rule_change_contexts``. ``contexts`` is accepted
    during APIND's rollout so a response-format rename does not silently lose
    a completed review analysis.
    """
    raw_contexts = body.get("rule_change_contexts")
    if raw_contexts is None:
        raw_contexts = body.get("rule_change_context")
    if raw_contexts is None:
        raw_contexts = body.get("contexts")
    if raw_contexts is None and (body.get("context_tag") is not None or body.get("direction") is not None):
        raw_contexts = [body]
    if isinstance(raw_contexts, dict):
        raw_contexts = [raw_contexts]
    if not isinstance(raw_contexts, list):
        return []

    response_version = body.get("analysis_version")
    normalized: list[dict[str, Any]] = []
    for item in raw_contexts:
        if not isinstance(item, dict):
            continue
        context_tag = str(item.get("context_tag") or "").strip().lower()
        direction = str(item.get("direction") or "").strip().lower()
        if context_tag not in RULE_CHANGE_CONTEXT_TAGS or direction not in RULE_CHANGE_CONTEXT_DIRECTIONS[context_tag]:
            logger.warning(
                "Ignoring unsupported APIND rule-change context: context_tag=%s direction=%s",
                context_tag,
                direction,
            )
            continue

        confidence = item.get("confidence")
        try:
            confidence = float(confidence) if confidence is not None else None
        except (TypeError, ValueError):
            confidence = None
        if confidence is not None and not 0 <= confidence <= 1:
            confidence = None

        evidence = item.get("evidence") or item.get("reason") or item.get("rationale")
        normalized.append(
            {
                "context_tag": context_tag,
                "direction": direction,
                "evidence": evidence,
                "confidence": confidence,
                "analysis_version": item.get("analysis_version") or response_version,
            }
        )
    return normalized


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _review_type_for(event: Event, review: EventReview) -> str:
    return REVIEW_TYPE_SPACE if int(event.proposer_id) == int(review.user_id) else REVIEW_TYPE_EVENT


def build_apind_review_payload(event: Event, review: EventReview) -> dict[str, Any]:
    space = event.space
    review_type = _review_type_for(event, review)
    reviewer_role = "PROPOSER" if review_type == REVIEW_TYPE_SPACE else "PARTICIPANT"
    return {
        "event_id": int(event.id),
        "space_id": int(event.space_id),
        "review_id": int(review.id),
        "review_type": review_type,
        "reviewer": {
            "user_id": int(review.user_id),
            "role": reviewer_role,
        },
        "event": {
            "title": event.title,
            "activity_date": _json_value(event.activity_date),
            "start_time": event.start_time,
            "end_time": event.end_time,
        },
        "space": {
            "name": getattr(space, "name", None),
            "address": getattr(space, "address", None),
        },
        "review": {
            "overall_experience_rating": review.overall_experience_rating,
            "space_suitability": review.space_suitability,
            "atmosphere_keywords": list(review.atmosphere_keywords or []),
            "one_line_comment": review.one_line_comment,
            "space_rating": review.space_rating,
            "content_rating": review.content_rating,
            "operation_rating": review.operation_rating,
            "food_rating": review.food_rating,
            "additional_comments": review.additional_comments,
            "operation_adjustment_feedback": review.operation_adjustment_feedback,
            "final_open_comments": review.final_open_comments,
            "review_images": list(review.review_images or []),
        },
        "created_at": review.created_at.isoformat() if review.created_at else None,
    }


async def submit_review_to_apind_and_cache(
    db: AsyncSession,
    *,
    event: Event,
    review: EventReview,
    locale: str | None = None,
) -> EventReviewSummaryCache | None:
    normalized_locale = normalize_locale(locale)
    from app.services.moderation_core import rows
    hidden=await rows(db,"SELECT target_id FROM moderation_visibility WHERE target_type IN ('EVENT_REVIEW','SPACE_REVIEW') AND target_id=:id AND hidden",{'id':int(review.id)})
    if hidden: return None
    payload = build_apind_review_payload(event, review)
    review_type = str(payload["review_type"])
    # A review edit invalidates its prior semantic classification. It is only
    # eligible for a rule-change signal after APIND analyzes the latest text.
    review.apind_rule_change_contexts = None
    review.apind_rule_change_analysis_status = "PENDING"
    review.apind_rule_change_analyzed_at = None
    from app.services.operating_history_service import sync_review_opinions
    status_code, body = await api_and_d_client.submit_review_summary(payload, locale=normalized_locale)
    now = utc_now_naive()

    cache = (
        await db.execute(
            select(EventReviewSummaryCache).where(
                EventReviewSummaryCache.event_id == int(event.id),
                EventReviewSummaryCache.review_type == review_type,
                EventReviewSummaryCache.locale == normalized_locale,
                EventReviewSummaryCache.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if cache is None:
        cache = EventReviewSummaryCache(
            event_id=int(event.id),
            space_id=int(event.space_id),
            review_type=review_type,
            locale=normalized_locale,
        )
        db.add(cache)

    moderation_history=await rows(db,"SELECT 1 FROM moderation_visibility v JOIN event_reviews r ON r.id=v.target_id JOIN events e ON e.id=r.event_id WHERE v.target_type IN ('EVENT_REVIEW','SPACE_REVIEW') AND v.hidden AND e.space_id=:space LIMIT 1",{'space':int(event.space_id)})
    cache.last_review_id = int(review.id)
    cache.last_synced_at = now
    cache.locale = normalized_locale
    cache.payload = {**payload, "locale": normalized_locale}
    cache.response = body if isinstance(body, (dict, list)) else {"raw": str(body)}

    if status_code == 200 and isinstance(body, dict) and body.get("status") == "SUCCESS":
        review.apind_rule_change_contexts = _rule_change_contexts_from_response(body)
        review.apind_rule_change_analysis_status = "SUCCESS"
        review.apind_rule_change_analyzed_at = now
        await sync_review_opinions(db, review)
        cache.status = "SUCCESS"
        cache.review_count = int(body.get("review_count") or 0)
        cache.ai_summary = None if moderation_history else str(body.get("ai_summary") or "").strip() or None
        if moderation_history: cache.status = "PENDING"
        cache.error_message = None
        await db.flush()
        return cache

    cache.status = "ERROR"
    cache.error_message = f"status={status_code} body={body}"
    review.apind_rule_change_analysis_status = "ERROR"
    review.apind_rule_change_analyzed_at = now
    await sync_review_opinions(db, review)
    await db.flush()
    logger.warning(
        "APIND review summary submit failed: event_id=%s review_id=%s review_type=%s status=%s body=%s",
        event.id,
        review.id,
        review_type,
        status_code,
        body,
    )
    return cache
