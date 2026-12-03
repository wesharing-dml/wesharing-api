"""
Deliberation 도메인 API.
"""
from __future__ import annotations

from app.services.consent_policy_service import reservation_contact_for_owner
from app.utils.participant_capacity import (
    CapacityAdjustmentError,
    capacity_preview,
    normalize_capacity_field,
    normalize_option_capacity,
    option_capacity,
    parse_capacity,
)
from app.services.operating_history_service import record_approved_conditions, frozen_policy_space

from collections import Counter
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config.base_config import config
from app.config.db import AsyncSessionLocal, get_async_db
from app.i18n.messages import normalize_locale
from app.models.event_deliberation_evidence_submissions import EventDeliberationEvidenceSubmission
from app.models.event_deliberations import EventDeliberation
from app.models.event_deliberation_peer_groups import EventDeliberationPeerGroup
from app.models.event_deliberation_peer_opinions import EventDeliberationPeerOpinion
from app.models.event_live_issues import EventLiveIssue
from app.models.event_participants import EventParticipant
from app.models.event_reviews import EventReview
from app.models.events import Event
from app.models.norms import SpaceNorm
from app.models.outcome_affordances import SpaceOutcomeAffordance
from app.models.peer_group_members import PeerGroupMember
from app.models.peer_group_join_requests import PeerGroupJoinRequest
from app.models.peer_groups import PeerGroup
from app.models.push_notifications import PushNotification
from app.models.space_images import SpaceImage
from app.models.spaces import Space
from app.models.users import User
from app.models.user_profiles import UserProfile
from app.routes.users import get_user_from_token
from app.schemas.deliberations import (
    DeliberationCreateRequest,
    DeliberationEvidenceRequestResponse,
    DeliberationEvidenceSubmissionResponse,
    DeliberationEvidenceSubmissionUpsertRequest,
    DeliberationLightAdjustmentSubmitRequest,
    PeerEvidenceReviewDecisionResponse,
    PeerEvidenceReviewDetailResponse,
    PeerEvidenceReviewOption,
    PeerEvidenceReviewParticipantReview,
    PeerEvidenceReviewParticipantSignal,
    PeerEvidenceReviewSubmitRequest,
    PeerEvidenceReviewSummaryItem,
    DeliberationLightReviewDecisionRequest,
    DeliberationSpaceUsageRejectRequest,
    DeliberationLightReviewDetailResponse,
    LightReviewProposalProgress,
    LightReviewProposalChangeItem,
    LightReviewProposalVersionCard,
    LightReviewProposalViewEventCard,
    LightReviewProposalViewResponse,
    DeliberationLightReviewQueueItem,
    DeliberationLightReviewQueueResponse,
    PeerGroupCreateRequest,
    PeerGroupListResponse,
    PeerGroupRecommendationListResponse,
    PeerGroupRecommendationResponse,
    PeerGroupMemberResponse,
    PeerGroupMemberBulkAddRequest,
    PeerGroupMemberBulkAddResponse,
    PeerGroupMemberSingleAddRequest,
    PeerGroupMemberSingleAddResponse,
    PeerGroupMemberRemoveResponse,
    PeerGroupDeleteResponse,
    PeerGroupInvitationDecisionRequest,
    PeerGroupInvitationDetailResponse,
    PeerGroupJoinRequestCreateRequest,
    PeerGroupJoinRequestDecisionRequest,
    PeerGroupJoinRequestListResponse,
    PeerGroupJoinRequestResponse,
    PeerGroupResponse,
    PeerGroupUserCandidateListResponse,
    PeerGroupUserCandidateResponse,
    PeerOpinionDraftRequest,
    PeerOpinionListResponse,
    PeerOpinionResponse,
    PeerOpinionSubmitRequest,
    PeerDeliberationSummaryResponse,
    GeneralDeliberationAggregateResponse,
    DeliberationResponse,
    ProposerDeliberationReviewResponse,
    ProposerOptionItem,
    ProposerOptionSelectRequest,
    GeneralDeliberationProviderDecisionRequest,
    GeneralDeliberationConditionConsentRequest,
    PeerSelectedOptionViewResponse,
    D9ProposalFinalPreviewResponse,
    D9AppliedRuleCard,
    D9ReviewResultCard,
    D9ActivityPreview,
)
from app.schemas.notifications import PushNotificationType
from app.schemas.users import UserStatus
from app.services import api_and_d_client, risk_score_calculator
from app.services.badge_policy_service import evaluate_award_and_notify_badges
from app.services.consent_policy_service import consent_status
from app.services.deep_link_service import peer_group_invite_link_pair
from app.services.event_lifecycle_service import (
    EVENT_LIFECYCLE_CANCELLED,
    EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS,
    EVENT_LIFECYCLE_REJECTED,
    set_event_lifecycle_from_policy_status,
)
from app.services.event_payment_service import create_event_payment, get_payment_by_event
from app.services.event_policy_check_service import evaluate_event_policy_checks, with_policy_check_display_details
from app.services.moderation_core import policy_lock, audit
from app.services.push_notification_service import enqueue_push_notification
from app.services.rule_change_apind_service import enqueue_local_rule_change_proposal_notification
from app.services.space_calendar_service import event_schedule_availability_code, release_event_occupancy
from app.services.space_sync_service import sync_space_to_apind
from app.utils.display_labels import display_rule_value
from app.utils.file_util import S3FileUtil

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/deliberations")
LIGHT_REVIEW_EVENT_STATUSES = {"light_deliberation_required"}
LIGHT_REVIEW_CLOSED_STATUSES = {"COMPLETED", "REJECTED", "CANCELLED"}
SPACE_USAGE_REJECTION_EVENT_STATUSES = {
    "light_deliberation_required",
    "need_deliberation",
    "deliberation_requested",
}
SPACE_USAGE_REJECTION_DELIBERATION_STATUSES = {"REQUESTED", "IN_REVIEW", "REWORK_REQUIRED"}
PEER_JOIN_REQUEST_TYPE = "JOIN_REQUEST"
PEER_INVITATION_REQUEST_TYPE = "INVITATION"


def _approve_schedule_exception_for_event(
    event: Event,
    *,
    deliberation_id: int,
    approval_type: str,
    approved_at: datetime,
) -> None:
    """Record an event-only exception after the appropriate adjustment is approved."""
    result = dict(event.proposal_check_result) if isinstance(event.proposal_check_result, dict) else {}
    items = result.get("items") if isinstance(result.get("items"), list) else []
    schedule_item = next((item for item in items if isinstance(item, dict) and item.get("sequence") == 9), None)
    details = schedule_item.get("details") if isinstance(schedule_item, dict) and isinstance(schedule_item.get("details"), dict) else {}
    kind = details.get("schedule_exception_kind")
    if kind not in {"SPACE_OUTSIDE_OPERATING_HOURS", "SPACE_CLOSED_WEEKDAY", "SPACE_CLOSED_HOLIDAY"}:
        return
    if kind in {"SPACE_CLOSED_WEEKDAY", "SPACE_CLOSED_HOLIDAY"} and approval_type != "GENERAL_DELIBERATION":
        return
    result["schedule_exception"] = {
        "status": "APPROVED",
        "kind": kind,
        "deliberation_id": deliberation_id,
        "approval_type": approval_type,
        "approved_at": approved_at.isoformat(),
        "activity_start_at": event.activity_start_at.isoformat() if event.activity_start_at else None,
        "activity_end_at": event.activity_end_at.isoformat() if event.activity_end_at else None,
    }
    event.proposal_check_result = result


SPACE_RULE_SUMMARY_LABELS = {
    "operation_period": "운영 기간",
    "operation_hours": "운영시간",
    "min_capacity": "최소 인원",
    "max_capacity": "수용 인원",
    "entry_method": "출입 방식",
    "entry_notice": "출입 안내",
    "approval_method": "운영 승인 방법",
    "allowed_decibel": "소음 기준",
    "quiet_hours": "정숙 시간",
    "restricted_equipment": "사용 제한 장비",
    "cleanup_items": "정리 기준",
    "food_policy": "음식 정책",
    "alcohol_policy": "음주 정책",
    "provided_equipment": "제공 장비",
    "pricing": "요금 정책",
}
SPACE_RULE_SUMMARY_ORDER = [
    "operation_period",
    "operation_hours",
    "min_capacity",
    "max_capacity",
    "approval_method",
    "entry_method",
    "entry_notice",
    "allowed_decibel",
    "quiet_hours",
    "restricted_equipment",
    "cleanup_items",
    "food_policy",
    "alcohol_policy",
    "provided_equipment",
    "pricing",
]


def _log_json(value: object, *, max_len: int = 2000) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, default=str)[:max_len]
    except Exception:
        return str(value)[:max_len]


def _is_apind_space_not_found(status_code: int | None, body: object) -> bool:
    """Whether a deliberation option request failed because APIND lacks the space."""
    if status_code != 404:
        return False
    if not isinstance(body, dict):
        return False
    detail = str(body.get("detail") or body.get("content") or body.get("message") or "")
    return "공간을 찾을 수 없습니다" in detail or "space" in detail.lower()


def _api_and_d_deliberation_event_id(deliberation: EventDeliberation, *, phase: str = "final") -> str:
    profile = str(config.ENV_PROFILE or config.ENVIRONMENT or "default").strip().lower() or "default"
    safe_profile = re.sub(r"[^a-z0-9_-]+", "-", profile).strip("-") or "default"
    safe_phase = re.sub(r"[^a-z0-9_-]+", "-", str(phase).strip().lower()).strip("-") or "final"
    return f"dml-{safe_profile}-event-{deliberation.event_id}-delib-{deliberation.id}-{safe_phase}"


def _select_space_rule_set_for_display(space: Space) -> object | None:
    rule_sets = [rule_set for rule_set in (space.space_rule_sets or []) if getattr(rule_set, "deleted_at", None) is None]
    if not rule_sets:
        return None
    active_rule_set = next((rule_set for rule_set in rule_sets if getattr(rule_set, "is_active", False)), None)
    if active_rule_set is not None:
        return active_rule_set
    return max(
        rule_sets,
        key=lambda rule_set: (
            getattr(rule_set, "updated_at", None) or getattr(rule_set, "created_at", None) or datetime.min,
            getattr(rule_set, "id", 0) or 0,
        ),
    )


def _space_rule_summary_label(key: str) -> str:
    return SPACE_RULE_SUMMARY_LABELS.get(key, key)


def _space_rule_summary_detail(key: str, value: object) -> str:
    if key == "pricing" and isinstance(value, dict):
        if value.get("is_free") is True:
            return "무료"
        base_fee = value.get("base_fee_per_hour") or value.get("usage_fee")
        if base_fee not in (None, "", 0):
            return f"기본요금 {base_fee}원"
    text = _display_text(value)
    if text is None:
        return ""
    if key in {"min_capacity", "max_capacity"} and text.isdigit():
        return f"{text}명"
    return text


def _is_space_owner(user_id: int, space: Space) -> bool:
    return space.owner_id == f"u_{user_id}"


def _space_owner_user_id(space: Space | None) -> int | None:
    if space is None:
        return None

    owner_id = (space.owner_id or "").strip()
    if owner_id.startswith("u_"):
        owner_id = owner_id[2:]
    if not owner_id.isdigit():
        return None
    return int(owner_id)


async def _peer_group_space_owner_user_id(session: AsyncSession, group: PeerGroup) -> int | None:
    if group.space_id is None:
        return None
    result = await session.execute(
        select(Space)
        .where(Space.id == int(group.space_id), Space.deleted_at.is_(None))
        .limit(1)
    )
    return _space_owner_user_id(result.scalar_one_or_none())


def _compact_match_text(value: object, *, drop_digits: bool = False) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    chars = []
    for char in text:
        if drop_digits and char.isdigit():
            continue
        if char.isalnum() or "\uac00" <= char <= "\ud7a3":
            chars.append(char)
    return "".join(chars)


def _is_unscoped_peer_group_relevant_to_space(group: PeerGroup, space: Space | None) -> bool:
    """Legacy peer groups may not have space_id; match them by owner + space text."""
    if space is None:
        return False
    if group.space_id is not None:
        return int(group.space_id) == int(space.id)

    group_parts = [
        group.group_name,
        group.description,
        group.address,
        " ".join(str(tag) for tag in (group.tags or [])),
    ]
    group_text = _compact_match_text(" ".join(str(part or "") for part in group_parts))
    group_text_no_digits = _compact_match_text(" ".join(str(part or "") for part in group_parts), drop_digits=True)
    if not group_text:
        return False

    for candidate in [space.name, space.address, space.space_id, space.space_type_description]:
        candidate_text = _compact_match_text(candidate)
        candidate_no_digits = _compact_match_text(candidate, drop_digits=True)
        for needle in {candidate_text, candidate_no_digits}:
            if len(needle) >= 3 and (needle in group_text or needle in group_text_no_digits):
                return True
        if len(group_text_no_digits) >= 3 and candidate_no_digits and group_text_no_digits in candidate_no_digits:
            return True
    return False


def _active_peer_groups():
    return select(PeerGroup).where(PeerGroup.status == "ACTIVE", PeerGroup.deleted_at.is_(None))


async def _load_space_owner_peer_groups(session: AsyncSession, *, space: Space | None) -> list[PeerGroup]:
    if space is None:
        return []

    owner_user_id = _space_owner_user_id(space)
    owner_or_exact_space_conditions = [PeerGroup.space_id == space.id]
    if owner_user_id is not None:
        owner_or_exact_space_conditions.append(PeerGroup.created_by_user_id == owner_user_id)

    result = await session.execute(
        _active_peer_groups()
        .where(
            or_(PeerGroup.space_id == space.id, PeerGroup.space_id.is_(None)),
            or_(*owner_or_exact_space_conditions),
        )
        .order_by((PeerGroup.space_id == space.id).desc(), PeerGroup.id.asc())
    )
    return [
        group
        for group in result.scalars().all()
        if _is_unscoped_peer_group_relevant_to_space(group, space)
    ]


def _is_light_review_eligible_event(event: Event) -> bool:
    status = event.status or ""
    proposal_check_status = (event.proposal_check_status or "").upper()
    return proposal_check_status == "LIGHT_DELIBERATION" and status in {
        "light_deliberation_required",
        "deliberation_requested",
    }


def _can_space_owner_reject_usage(
    *,
    deliberation: EventDeliberation,
    event: Event | None,
    space: Space | None,
    user_id: int | None,
) -> bool:
    """결제 전 활성 숙의에서만 공간 제공자의 최종 거절을 허용한다."""
    if event is None or space is None or user_id is None:
        return False
    return (
        _is_space_owner(int(user_id), space)
        and (event.lifecycle_status or "") not in {"PAYMENT_PENDING", "PAYMENT_COMPLETED", "EVENT_IN_PROGRESS", "EVENT_COMPLETED", "REJECTED", "CANCELLED", "FAILED", "EXPIRED_UNPAID"}
        and (event.status or "") in SPACE_USAGE_REJECTION_EVENT_STATUSES
        and (deliberation.status or "") in (
            {"REQUESTED", "IN_REVIEW"} if (event.proposal_check_status or "").upper() == "GENERAL_DELIBERATION"
            else SPACE_USAGE_REJECTION_DELIBERATION_STATUSES
        )
    )


def _light_review_event_filter():
    return and_(
        Event.proposal_check_status == "LIGHT_DELIBERATION",
        Event.status.in_(["light_deliberation_required", "deliberation_requested"]),
    )


def _active_action_notification_filter() -> Any:
    return or_(
        PushNotification.payload["action_completed"].astext.is_(None),
        PushNotification.payload["action_completed"].astext != "true",
    )


def _mark_notification_action_completed(
    notification: PushNotification,
    *,
    completed_at: datetime,
    completed_action_code: str | None = None,
    reason: str | None = None,
) -> None:
    payload = dict(notification.payload or {})
    payload["action_completed"] = True
    payload["action_completed_at"] = completed_at.isoformat()
    if completed_action_code:
        payload["completed_action_code"] = completed_action_code
    if reason:
        payload["completion_reason"] = reason
    notification.payload = payload
    notification.updated_at = completed_at


async def _close_general_rejection_requests(session: AsyncSession, *, deliberation: EventDeliberation) -> None:
    codes = {"PEER_SUPPORT_REQUEST", "PROPOSER_OPTION_SELECTION_REQUIRED", "GENERAL_DELIBERATION_PROVIDER_DECISION_REQUIRED"}
    notices = (await session.execute(select(PushNotification).where(
        PushNotification.deleted_at.is_(None),
        or_(PushNotification.payload["deliberation_id"].astext == str(deliberation.id),
            PushNotification.payload["event_id"].astext == str(deliberation.event_id)),
        PushNotification.payload["action_code"].astext.in_(codes),
        _active_action_notification_filter(),
    ))).scalars().all()
    for notice in notices:
        _mark_notification_action_completed(notice, completed_at=deliberation.completed_at,
            completed_action_code="EVENT_SPACE_USAGE_REJECTED", reason="INITIAL_REJECTION")
        notice.target_endpoint = f"/api/deliberations/{deliberation.id}/peer-proposal-summary"
        notice.target_method = "GET"
        notice.target_params = {"deliberation_id": deliberation.id, "event_id": deliberation.event_id}
        notice.payload = {**(notice.payload or {}), "rejection_stage": "INITIAL", "view_mode": "result"}


async def _close_light_review_required_notifications(
    session: AsyncSession,
    *,
    event_id: int,
    owner_user_id: int,
    completed_action_code: str | None = None,
    reason: str | None = None,
) -> None:
    """경량 숙의 결정 후 남아있는 검토 요청 알림을 히스토리로 남기고 완료 표시한다."""
    now = datetime.utcnow()
    stmt = select(PushNotification).where(
        PushNotification.deleted_at.is_(None),
        PushNotification.user_id == owner_user_id,
        PushNotification.payload["event_id"].astext == str(event_id),
        PushNotification.payload["action_code"].astext == "LIGHT_REVIEW_REQUIRED",
        _active_action_notification_filter(),
    )
    result = await session.execute(stmt)
    for notification in result.scalars().all():
        _mark_notification_action_completed(
            notification,
            completed_at=now,
            completed_action_code=completed_action_code,
            reason=reason,
        )


def _light_review_viewer_state(
    *,
    deliberation: EventDeliberation,
    space: Space | None,
    viewer_user_id: int | None,
    is_participant: bool = False,
) -> dict[str, Any]:
    role: Literal["proposer", "space_owner", "participant", "guest"] = "guest"
    if viewer_user_id is not None and int(deliberation.proposer_id) == int(viewer_user_id):
        role = "proposer"
    elif viewer_user_id is not None and _is_space_owner(int(viewer_user_id), space):
        role = "space_owner"
    elif is_participant:
        role = "participant"

    approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
    light_adjustment = approval_context.get("light_adjustment") if isinstance(approval_context.get("light_adjustment"), dict) else {}
    has_submission = isinstance(light_adjustment.get("proposer_submission"), dict)
    owner_review = light_adjustment.get("owner_review") if isinstance(light_adjustment.get("owner_review"), dict) else {}
    approved = owner_review.get("decision") == "approve" or deliberation.status == "COMPLETED"

    # A self-owned event still needs the owner's review after submission.
    can_review = bool(viewer_user_id is not None and space is not None and _is_space_owner(int(viewer_user_id), space)
                      and has_submission and not approved and owner_review.get("decision") != "rework_required")
    if can_review:
        role = "space_owner"
    can_submit = viewer_user_id is not None and int(deliberation.proposer_id) == int(viewer_user_id) and not approved and not can_review
    if approved and role == "proposer":
        next_step = "PAYMENT"
    elif can_review:
        next_step = "REVIEW_LIGHT_ADJUSTMENT"
    elif can_submit:
        next_step = "SUBMIT_LIGHT_ADJUSTMENT"
    elif role == "proposer" and has_submission:
        next_step = "WAIT_OWNER_REVIEW"
    else:
        next_step = "NONE"
    return {
        "viewer_role": role,
        "can_submit_light_adjustment": can_submit,
        "can_review_light_adjustment": can_review,
        "can_submit_provider_decision": False,
        "can_submit_condition_consent": False,
        "can_reject_space_usage": _can_space_owner_reject_usage(
            deliberation=deliberation,
            event=getattr(deliberation, "event", None),
            space=space,
            user_id=viewer_user_id,
        ),
        "next_step_for_viewer": next_step,
    }


def _raise_light_review_redirect(event: Event) -> None:
    raise HTTPException(
        status_code=409,
        detail={
            "code": "LIGHT_DELIBERATION_REVIEW_REQUIRED",
            "content": "경량 숙의는 일반 숙의 상세 API가 아니라 경량 숙의 전용 API를 사용해야 합니다.",
            "event_id": event.id,
            "effective_event_status": event.status,
            "suggested_endpoint": f"/api/deliberations/events/{event.id}/light-review/proposal-view",
            "suggested_method": "GET",
        },
    )


def _extract_peer_member_ids(member_ids: object) -> list[int]:
    if isinstance(member_ids, list):
        return [int(member_id) for member_id in member_ids if isinstance(member_id, (int, str)) and str(member_id).isdigit()]
    if isinstance(member_ids, dict):
        values = member_ids.get("user_ids") or member_ids.get("members") or member_ids.get("ids") or []
        if isinstance(values, list):
            return [int(member_id) for member_id in values if isinstance(member_id, (int, str)) and str(member_id).isdigit()]
    return []


async def _ensure_light_deliberation_for_event(
    session: AsyncSession,
    *,
    event_id: int,
    viewer_user_id: int,
    include_closed: bool = False,
) -> EventDeliberation | None:
    existing_stmt = (
        select(EventDeliberation)
        .join(Event, EventDeliberation.event_id == Event.id)
        .where(
            EventDeliberation.event_id == event_id,
            EventDeliberation.deleted_at.is_(None),
            Event.deleted_at.is_(None),
        )
        .options(
            selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
            selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
        )
    )
    existing = (await session.execute(existing_stmt)).scalar_one_or_none()
    if existing is not None:
        event = existing.event
        if event is None or not _is_light_review_eligible_event(event):
            if event is not None and (event.proposal_check_status or "").upper() == "GENERAL_DELIBERATION":
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "GENERAL_DELIBERATION_ROUTE_REQUIRED",
                        "content": "함께조정은 일반 숙의 상세 API를 사용해야 합니다.",
                        "event_id": event.id,
                        "effective_event_status": event.status,
                        "suggested_endpoint": f"/api/deliberations/events/{event.id}",
                        "suggested_method": "GET",
                    },
                )
            if include_closed and event is not None and (event.proposal_check_status or "").upper() == "LIGHT_DELIBERATION":
                context = _approval_context_copy(existing)
                adjustment = _approval_context_child_copy(context, "light_adjustment")
                has_history = isinstance(adjustment.get("proposer_submission"), dict) or isinstance(context.get("space_usage_rejection"), dict)
                if has_history and (existing.status in LIGHT_REVIEW_CLOSED_STATUSES or event.lifecycle_status in {
                    EVENT_LIFECYCLE_CANCELLED, EVENT_LIFECYCLE_REJECTED,
                }):
                    return existing
            return None
        return existing

    event_stmt = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(
            selectinload(Event.space).selectinload(Space.space_rule_sets),
            selectinload(Event.space).selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
            selectinload(Event.deliberation),
        )
    )
    event = (await session.execute(event_stmt)).scalar_one_or_none()
    if event is None or event.space is None:
        return None

    is_proposer = int(event.proposer_id) == int(viewer_user_id)
    is_owner = _is_space_owner(int(viewer_user_id), event.space)
    if not (is_proposer or is_owner):
        return None

    if not _is_light_review_eligible_event(event):
        return None
    if event.deliberation is not None:
        return event.deliberation

    now = datetime.utcnow()
    draft_deliberation = EventDeliberation(
        event_id=event.id,
        space_id=event.space_id,
        proposer_id=event.proposer_id,
        status="REQUESTED",
        risk_score=(event.risk_assess_result or {}).get("risk_score") if isinstance(event.risk_assess_result, dict) else None,
        risk_class=(event.risk_assess_result or {}).get("risk_class") if isinstance(event.risk_assess_result, dict) else None,
        proposal_content=(event.special_requests or event.purpose or "경량 숙의 조정 제안"),
        requester_notes=event.special_requests,
        conflict_points=_build_conflict_points(event, event.risk_assess_result if isinstance(event.risk_assess_result, dict) else {}),
        event_summary_snapshot=_event_summary_snapshot(event),
        space_rule_summary=_space_rule_summary(event.space),
        peer_group_snapshot={"groups": [], "selected_peer_group_ids": []},
        peer_response_target_count=0,
        peer_response_count=0,
        requested_at=now,
        deadline_at=now + timedelta(hours=24),
    )
    session.add(draft_deliberation)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        race_existing = (await session.execute(existing_stmt)).scalar_one_or_none()
        return race_existing
    return (await session.execute(existing_stmt)).scalar_one_or_none()


def _normalize_json_dict(value: object) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return {}
    return {}


def _build_api_and_d_core_issues(deliberation: EventDeliberation, submitted_payloads: list[dict] | None = None) -> list[dict]:
    items: list[dict] = []
    raw_conflicts = deliberation.conflict_points

    if isinstance(raw_conflicts, list):
        for idx, entry in enumerate(raw_conflicts, start=1):
            issue_id = f"issue_{idx}"
            label = ""
            if isinstance(entry, dict):
                issue_id = str(entry.get("issue_id") or entry.get("id") or entry.get("key") or issue_id)
                label = str(entry.get("label") or entry.get("title") or entry.get("name") or entry.get("reason") or "").strip()
            elif entry is not None:
                label = str(entry).strip()
            if label:
                items.append({"issue_id": issue_id, "label": label})

    if not items and submitted_payloads:
        seen: set[str] = set()
        for payload in submitted_payloads:
            selected = payload.get("checklist_selection")
            if not isinstance(selected, list):
                continue
            for text in selected:
                if not isinstance(text, str):
                    continue
                label = text.strip()
                if not label or label in seen:
                    continue
                seen.add(label)
                items.append({"issue_id": f"check_{len(items) + 1}", "label": label})

    if not items:
        items = [{"issue_id": "general_1", "label": "일반 검토 항목"}]
    return items


async def _build_peer_name_map(session: AsyncSession, peer_user_ids: list[int]) -> dict[int, str]:
    valid_ids = sorted({int(user_id) for user_id in peer_user_ids if str(user_id).isdigit()})
    if not valid_ids:
        return {}
    stmt = (
        select(User.id, User.nickname, User.email, UserProfile.nickname.label("profile_nickname"))
        .outerjoin(UserProfile, and_(UserProfile.user_id == User.id, UserProfile.deleted_at.is_(None)))
        .where(User.id.in_(valid_ids), User.deleted_at.is_(None))
    )
    rows = (await session.execute(stmt)).all()
    name_map: dict[int, str] = {}
    for user_id, user_nickname, email, profile_nickname in rows:
        nickname = str(profile_nickname or user_nickname or "").strip()
        if not nickname and email:
            nickname = str(email).split("@", 1)[0]
        if nickname:
            name_map[int(user_id)] = nickname
    return name_map


def _build_api_and_d_opinion(peer_user_id: int, payload: dict, issue_label_to_id: dict[str, str] | None = None, peer_name_by_id: dict[int, str] | None = None) -> dict:
    consensus = str(payload.get("ecs_opinion") or "").strip()
    concerns = str(payload.get("concerns") or "").strip()
    suggestions = str(payload.get("suggestions") or "").strip()

    selected_labels: list[str] = []
    selected = payload.get("checklist_selection")
    if isinstance(selected, list):
        selected_labels = [item.strip() for item in selected if isinstance(item, str) and item.strip()]

    checklist_text = f"선택한 검토 항목: {', '.join(selected_labels)}" if selected_labels else ""
    base_text = consensus or concerns or suggestions or checklist_text or "구체 의견 없음"
    if not consensus:
        consensus = base_text
    if not concerns:
        concerns = base_text
    if not suggestions:
        suggestions = base_text

    selected_issue_ids = []
    for label_or_id in selected_labels:
        selected_issue_ids.append((issue_label_to_id or {}).get(label_or_id, label_or_id))

    return {
        "peer_id": str(peer_user_id),
        "peer_name": (peer_name_by_id or {}).get(int(peer_user_id)) or f"peer_{peer_user_id}",
        "selected_issue_ids": selected_issue_ids,
        "consensus": consensus,
        "concerns": concerns,
        "suggestions": suggestions,
    }


def _build_api_and_d_ecs_summarize_payload(
    deliberation: EventDeliberation,
    submitted_entries: list[tuple[EventDeliberationPeerOpinion, dict]],
    peer_name_by_id: dict[int, str] | None = None,
    *,
    external_event_id: str | None = None,
) -> dict:
    """
    API&D ECS 요약 명세(event_id + core_issues + opinion)에 맞는 페이로드를 생성한다.
    API&D는 피어 의견 1건씩 누적 저장/요약하므로, 현재까지 제출된 의견 중 최신 제출 건을 전송한다.
    """
    submitted_payloads = [payload for _, payload in submitted_entries]
    core_issues = _build_api_and_d_core_issues(deliberation, submitted_payloads)
    issue_label_to_id = {
        str(item.get("label")): str(item.get("issue_id"))
        for item in core_issues
        if isinstance(item, dict) and item.get("label") and item.get("issue_id")
    }
    latest_opinion_row, latest_payload = submitted_entries[-1]

    locale = _deliberation_locale(deliberation)
    return {
        "event_id": external_event_id or _api_and_d_deliberation_event_id(deliberation, phase="progress"),
        "dml_event_id": str(deliberation.event_id),
        "deliberation_id": str(deliberation.id),
        "locale": locale,
        "language": locale,
        "output_language": "English" if locale == "en" else "Korean",
        "core_issues": core_issues,
        "opinion": _build_api_and_d_opinion(latest_opinion_row.peer_user_id, latest_payload, issue_label_to_id, peer_name_by_id),
    }


def _peer_group_to_response(
    group: PeerGroup,
    members: list[PeerGroupMember],
    my_user_id: int,
    member_nickname_map: dict[int, str] | None = None,
) -> PeerGroupResponse:
    is_joined_by_me = any(
        int(member.user_id) == int(my_user_id)
        and member.status == "ACTIVE"
        and member.deleted_at is None
        for member in members
    )
    return PeerGroupResponse(
        id=group.id,
        space_id=group.space_id,
        base_space_id=group.space_id,
        created_by_user_id=group.created_by_user_id,
        is_created_by_me=bool(group.created_by_user_id == my_user_id),
        is_joined_by_me=is_joined_by_me,
        group_name=group.group_name,
        description=group.description,
        tags=group.tags or [],
        address=group.address,
        member_count=len(members),
        members=[
            PeerGroupMemberResponse(
                user_id=member.user_id,
                role=member.role,
                status=member.status,
                nickname=(member_nickname_map or {}).get(int(member.user_id)),
            )
            for member in members
            if member.deleted_at is None
        ],
    )


def _collect_event_peer_group_keywords(event: Event, space: Space | None) -> list[str]:
    keywords: list[str] = []
    for value in [
        event.title,
        event.purpose,
        event.special_requests,
        event.participation_mode,
        event.noise_level,
        event.food_policy,
        event.alcohol_policy,
        space.name if space else None,
        space.address if space else None,
        space.space_type if space else None,
        space.space_type_description if space else None,
    ]:
        if isinstance(value, str) and value.strip():
            keywords.extend(part.strip().lower() for part in value.replace("/", " ").replace(",", " ").split() if part.strip())
    if isinstance(event.categories, list):
        keywords.extend(str(category).strip().lower() for category in event.categories if str(category).strip())
    return sorted({keyword for keyword in keywords if len(keyword) >= 2})


def _recommend_peer_group_for_event(
    *,
    group: PeerGroup,
    members: list[PeerGroupMember],
    my_user_id: int,
    event: Event,
    space: Space | None,
    query: str | None,
    member_nickname_map: dict[int, str] | None = None,
    locale: str | None = None,
) -> PeerGroupRecommendationResponse:
    base = _peer_group_to_response(group, members, my_user_id, member_nickname_map)
    score = 0.0
    reasons: list[str] = []

    normalized_query = (query or "").strip().lower()
    haystacks = [
        group.group_name or "",
        group.description or "",
        group.address or "",
        " ".join(str(tag) for tag in (group.tags or [])),
    ]
    searchable_text = " ".join(haystacks).lower()

    if group.space_id is not None and group.space_id == event.space_id:
        score += 60.0
        reasons.append("같은 공간 기반 피어그룹")

    if group.created_by_user_id is not None and group.created_by_user_id == _space_owner_user_id(space):
        score += 25.0
        reasons.append("공간 제공자가 생성한 피어그룹")

    event_keywords = _collect_event_peer_group_keywords(event, space)
    matched_keywords = [keyword for keyword in event_keywords if keyword and keyword in searchable_text]
    if matched_keywords:
        overlap = sorted(set(matched_keywords))[:3]
        score += min(30.0, float(len(set(matched_keywords)) * 8))
        reasons.append(f"이벤트 정보 매칭: {', '.join(overlap)}")

    if normalized_query:
        if normalized_query in searchable_text:
            score += 20.0
            reasons.append(f"검색어 일치: {query}")
        elif not matched_keywords:
            score -= 10.0

    if not reasons:
        reasons.append("활성 피어그룹 기본 추천")
        score += 5.0

    if base.is_joined_by_me:
        reasons.append("이미 가입한 피어그룹")
        score += 3.0

    if group.current_member_count and group.max_members and group.current_member_count >= group.max_members:
        reasons.append("정원 임박")
        score -= 5.0

    payload = base.model_dump()
    if normalize_locale(locale) == "en":
        payload["group_name"] = _localize_light_text(base.group_name, locale) or base.group_name
        payload["description"] = _localize_light_text(base.description, locale) or base.description
        payload["tags"] = [str(_localize_light_text(tag, locale) or tag) for tag in base.tags]
    payload["recommendation_score"] = round(max(score, 0.0), 2)
    payload["matched_reasons"] = [str(_localize_light_text(reason, locale) or reason) for reason in reasons]
    return PeerGroupRecommendationResponse(**payload)


def _join_request_to_response(row: PeerGroupJoinRequest, user: User | None) -> PeerGroupJoinRequestResponse:
    links = peer_group_invite_link_pair(row.peer_group_id, row.id)
    return PeerGroupJoinRequestResponse(
        request_id=row.id,
        peer_group_id=row.peer_group_id,
        user_id=row.user_id,
        applicant_nickname=user.nickname if user else None,
        applicant_email=user.email if user else None,
        status=row.status,  # type: ignore[arg-type]
        request_type=getattr(row, "request_type", PEER_JOIN_REQUEST_TYPE),  # type: ignore[arg-type]
        requested_role=getattr(row, "requested_role", "MEMBER") or "MEMBER",
        invited_by_user_id=getattr(row, "invited_by_user_id", None),
        motivation=row.motivation,
        skills=row.skills if isinstance(row.skills, list) else [],
        note=row.note,
        review_comment=row.review_comment,
        reviewed_by_user_id=row.reviewed_by_user_id,
        reviewed_at=row.reviewed_at,
        created_at=row.created_at,
        deep_link=links["deep_link"],
        universal_link=links["universal_link"],
        open_link=links["open_link"],
    )


async def _load_member_nickname_map(session: AsyncSession, members_map: dict[int, list[PeerGroupMember]]) -> dict[int, str]:
    user_ids: set[int] = set()
    for members in members_map.values():
        for member in members:
            if member.deleted_at is None:
                user_ids.add(int(member.user_id))

    if not user_ids:
        return {}

    user_stmt = select(User.id, User.nickname).where(User.id.in_(user_ids), User.deleted_at.is_(None))
    user_result = await session.execute(user_stmt)
    return {int(user_id): (nickname or "") for user_id, nickname in user_result.all()}


async def _peer_group_detail_response(
    session: AsyncSession,
    *,
    group: PeerGroup,
    my_user_id: int,
) -> PeerGroupResponse:
    members_stmt = select(PeerGroupMember).where(
        PeerGroupMember.peer_group_id == group.id,
        PeerGroupMember.deleted_at.is_(None),
        PeerGroupMember.status == "ACTIVE",
    )
    members_result = await session.execute(members_stmt)
    members = list(members_result.scalars().all())
    member_nickname_map = await _load_member_nickname_map(session, {int(group.id): members})
    return _peer_group_to_response(group, members, my_user_id, member_nickname_map)


async def _grant_peer_group_membership(
    session: AsyncSession,
    *,
    group: PeerGroup,
    user_id: int,
    role: str = "MEMBER",
) -> None:
    role_value = "LEADER" if role == "ADMIN" else role
    if role_value not in {"LEADER", "MEMBER"}:
        role_value = "MEMBER"
    member_stmt = select(PeerGroupMember).where(
        PeerGroupMember.peer_group_id == group.id,
        PeerGroupMember.user_id == user_id,
    )
    member_result = await session.execute(member_stmt)
    member = member_result.scalar_one_or_none()
    if member is None:
        session.add(PeerGroupMember(peer_group_id=group.id, user_id=user_id, role=role_value, status="ACTIVE"))
    else:
        member.role = role_value
        member.status = "ACTIVE"
        member.deleted_at = None

    await evaluate_award_and_notify_badges(
        session,
        user_id,
        trigger=f"peer_group_membership_granted:{group.id}",
    )


async def _create_peer_group_invitation(
    session: AsyncSession,
    *,
    group: PeerGroup,
    target_user_id: int,
    invited_by_user_id: int,
    role: str = "MEMBER",
) -> PeerGroupJoinRequest | None:
    requested_role = "LEADER" if role == "ADMIN" else role
    if requested_role not in {"LEADER", "MEMBER"}:
        requested_role = "MEMBER"
    pending_stmt = (
        select(PeerGroupJoinRequest)
        .where(
            PeerGroupJoinRequest.peer_group_id == group.id,
            PeerGroupJoinRequest.user_id == target_user_id,
            PeerGroupJoinRequest.deleted_at.is_(None),
            PeerGroupJoinRequest.status == "PENDING",
        )
        .order_by(PeerGroupJoinRequest.id.desc())
    )
    pending_result = await session.execute(pending_stmt)
    if pending_result.scalar_one_or_none() is not None:
        return None

    row = PeerGroupJoinRequest(
        peer_group_id=group.id,
        user_id=target_user_id,
        status="PENDING",
        request_type=PEER_INVITATION_REQUEST_TYPE,
        requested_role=requested_role,
        invited_by_user_id=invited_by_user_id,
        note="피어그룹 초대",
    )
    session.add(row)
    await session.flush()
    links = peer_group_invite_link_pair(group.id, row.id)

    await enqueue_push_notification(
        session,
        user_id=target_user_id,
        notification_type=PushNotificationType.SYSTEM_NOTICE,
        category="peer_verification_request",
        title="피어그룹 초대가 도착했습니다",
        body=f"{group.group_name} 그룹에서 멤버로 초대했습니다.",
        target_endpoint=f"/api/deliberations/peer-groups/{group.id}/join-requests/{row.id}/me",
        target_method="GET",
        target_params={"peer_group_id": group.id, "request_id": row.id},
        action_code="PEER_INVITE_ACCEPT_REQUIRED",
        payload={
            "peer_group_id": group.id,
            "request_id": row.id,
            "request_type": PEER_INVITATION_REQUEST_TYPE,
            "status": "PENDING",
            "deep_link": links["deep_link"],
            "universal_link": links["universal_link"],
            "open_link": links["open_link"],
        },
    )
    return row


async def _peer_group_invitation_detail_response(
    session: AsyncSession,
    *,
    group: PeerGroup,
    invitation: PeerGroupJoinRequest,
    my_user_id: int,
) -> PeerGroupInvitationDetailResponse:
    proposal_count_stmt = (
        select(func.count(EventDeliberation.id))
        .join(EventDeliberationPeerGroup, EventDeliberationPeerGroup.deliberation_id == EventDeliberation.id)
        .where(
            EventDeliberationPeerGroup.peer_group_id == group.id,
            EventDeliberation.deleted_at.is_(None),
            EventDeliberation.status.in_(["REQUESTED", "IN_REVIEW"]),
        )
    )
    proposal_count_result = await session.execute(proposal_count_stmt)
    active_proposal_count = int(proposal_count_result.scalar() or 0)

    user_stmt = select(User).where(User.id == invitation.user_id, User.deleted_at.is_(None))
    user_result = await session.execute(user_stmt)
    invited_user = user_result.scalar_one_or_none()

    return PeerGroupInvitationDetailResponse(
        invitation=_join_request_to_response(invitation, invited_user),
        peer_group=await _peer_group_detail_response(session, group=group, my_user_id=my_user_id),
        active_proposal_count=active_proposal_count,
    )


async def _require_peer_group_leader(session: AsyncSession, *, peer_group_id: int, user_id: int) -> PeerGroup:
    group_stmt = select(PeerGroup).where(PeerGroup.id == peer_group_id, PeerGroup.deleted_at.is_(None), PeerGroup.status == "ACTIVE")
    group_result = await session.execute(group_stmt)
    group = group_result.scalar_one_or_none()
    if group is None:
        raise HTTPException(status_code=404, detail={"code": "PEER_GROUP_NOT_FOUND", "content": "피어그룹을 찾을 수 없습니다."})

    # 생성자는 멤버 role 레코드가 누락/불일치해도 관리자 권한으로 허용
    if group.created_by_user_id is not None and int(group.created_by_user_id) == int(user_id):
        return group

    leader_stmt = select(PeerGroupMember).where(
        PeerGroupMember.peer_group_id == peer_group_id,
        PeerGroupMember.user_id == user_id,
        PeerGroupMember.deleted_at.is_(None),
        PeerGroupMember.status == "ACTIVE",
        PeerGroupMember.role.in_(["LEADER", "ADMIN"]),
    )
    leader_result = await session.execute(leader_stmt)
    if leader_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=403, detail={"code": "PEER_GROUP_ADMIN_ONLY", "content": "피어그룹 관리자만 수행할 수 있습니다."})

    return group


async def _sync_peer_group_member_snapshot(session: AsyncSession, group: PeerGroup) -> int:
    member_count_stmt = select(func.count()).select_from(PeerGroupMember).where(
        PeerGroupMember.peer_group_id == group.id,
        PeerGroupMember.deleted_at.is_(None),
        PeerGroupMember.status == "ACTIVE",
    )
    member_count_result = await session.execute(member_count_stmt)
    total_member_count = int(member_count_result.scalar() or 0)
    group.current_member_count = total_member_count

    member_ids_stmt = select(PeerGroupMember.user_id).where(
        PeerGroupMember.peer_group_id == group.id,
        PeerGroupMember.deleted_at.is_(None),
        PeerGroupMember.status == "ACTIVE",
    )
    member_ids_result = await session.execute(member_ids_stmt)
    group.member_ids = {"user_ids": [int(user_id) for user_id in member_ids_result.scalars().all()]}
    return total_member_count


async def _lock_peer_deliberation(session: AsyncSession, deliberation_id: int) -> EventDeliberation:
    deliberation = (await session.execute(
        select(EventDeliberation).where(
            EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None),
        ).with_for_update(of=EventDeliberation).execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if deliberation is None:
        raise HTTPException(404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
    return deliberation


def _assert_peer_opinion_open(deliberation: EventDeliberation) -> None:
    if deliberation.status not in {"REQUESTED", "IN_REVIEW"}:
        raise HTTPException(409, detail={
            "code": "PEER_OPINION_NOT_AVAILABLE", "content": "의견 수집이 종료된 조정입니다.",
            "deliberation_status": deliberation.status,
        })


async def _get_my_peer_opinion(session: AsyncSession, deliberation_id: int, user_id: int) -> EventDeliberationPeerOpinion | None:
    stmt = select(EventDeliberationPeerOpinion).where(
        EventDeliberationPeerOpinion.deliberation_id == deliberation_id,
        EventDeliberationPeerOpinion.peer_user_id == user_id,
        EventDeliberationPeerOpinion.deleted_at.is_(None),
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def _can_access_general_deliberation(
    session: AsyncSession,
    *,
    deliberation: EventDeliberation,
    user_id: int,
    event: Event | None = None,
) -> bool:
    if int(deliberation.proposer_id) == int(user_id):
        return True

    loaded_event = event
    if loaded_event is None:
        stmt = (
            select(Event)
            .where(Event.id == deliberation.event_id, Event.deleted_at.is_(None))
            .options(selectinload(Event.space))
        )
        loaded_event = (await session.execute(stmt)).scalar_one_or_none()

    if loaded_event is not None and loaded_event.space is not None and _is_space_owner(int(user_id), loaded_event.space):
        return True

    # Support-request notifications land here while opinions are still pending.
    # Match peer-proposal-summary access: only an assigned, non-deleted reviewer.
    return await _get_my_peer_opinion(session, int(deliberation.id), int(user_id)) is not None


def _opinion_to_response(opinion: EventDeliberationPeerOpinion) -> PeerOpinionResponse:
    return PeerOpinionResponse(
        deliberation_id=opinion.deliberation_id,
        peer_user_id=opinion.peer_user_id,
        status=opinion.status,
        draft_payload=opinion.draft_payload if isinstance(opinion.draft_payload, dict) else None,
        submitted_payload=opinion.submitted_payload if isinstance(opinion.submitted_payload, dict) else None,
        submitted_at=opinion.submitted_at,
    )


def _evidence_submission_to_response(
    submission: EventDeliberationEvidenceSubmission,
) -> DeliberationEvidenceSubmissionResponse:
    return DeliberationEvidenceSubmissionResponse(
        id=submission.id,
        deliberation_id=submission.deliberation_id,
        submitter_user_id=submission.submitter_user_id,
        status=submission.status,
        image_keys=submission.image_keys if isinstance(submission.image_keys, list) else [],
        action_note=submission.action_note,
        requested_at=submission.requested_at,
        submitted_at=submission.submitted_at,
        created_at=submission.created_at,
        updated_at=submission.updated_at,
    )


def _build_peer_evidence_review_options() -> list[PeerEvidenceReviewOption]:
    return [
        PeerEvidenceReviewOption(
            code="CONFIRMED",
            title="사실과 일치함",
            description="신뢰 기록으로 완료해도 충분합니다.",
        ),
        PeerEvidenceReviewOption(
            code="PARTIAL_COMPLEMENT_REQUIRED",
            title="일부 보완 필요함",
            description="보완해야 할 항목을 추가로 요청합니다.",
        ),
        PeerEvidenceReviewOption(
            code="ADDITIONAL_REVIEW_REQUIRED",
            title="추가 확인 필요함",
            description="추가 확인이 필요합니다.",
        ),
    ]


def _extract_peer_evidence_review(
    opinion: EventDeliberationPeerOpinion | None,
) -> PeerEvidenceReviewDecisionResponse | None:
    if opinion is None:
        return None
    payload = opinion.submitted_payload if isinstance(opinion.submitted_payload, dict) else {}
    review = payload.get("evidence_review") if isinstance(payload.get("evidence_review"), dict) else None
    if not isinstance(review, dict):
        draft = opinion.draft_payload if isinstance(opinion.draft_payload, dict) else {}
        review = draft.get("evidence_review") if isinstance(draft.get("evidence_review"), dict) else None
    if not isinstance(review, dict):
        return None
    submitted_at_raw = review.get("submitted_at")
    submitted_at = None
    if isinstance(submitted_at_raw, str):
        try:
            submitted_at = datetime.fromisoformat(submitted_at_raw)
        except ValueError:
            submitted_at = None
    return PeerEvidenceReviewDecisionResponse(
        decision=review.get("decision"),
        comment=review.get("comment"),
        reason_tags=review.get("reason_tags") if isinstance(review.get("reason_tags"), list) else [],
        submitted_at=submitted_at,
    )


async def _build_peer_evidence_review_detail(
    session: AsyncSession,
    *,
    deliberation: EventDeliberation,
    peer_opinion: EventDeliberationPeerOpinion,
) -> PeerEvidenceReviewDetailResponse:
    event = deliberation.event
    if event is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})

    submission_stmt = select(EventDeliberationEvidenceSubmission).where(
        EventDeliberationEvidenceSubmission.deliberation_id == deliberation.id,
        EventDeliberationEvidenceSubmission.submitter_user_id == deliberation.proposer_id,
        EventDeliberationEvidenceSubmission.deleted_at.is_(None),
    )
    submission = (await session.execute(submission_stmt)).scalar_one_or_none()

    host_proof_items: list[PeerEvidenceReviewSummaryItem] = []
    if submission is not None:
        host_proof_items.append(
            PeerEvidenceReviewSummaryItem(
                title="추가 증빙 이미지",
                detail=f"{len(submission.image_keys or [])}장 제출",
                item_type="IMAGE",
            )
        )
        if submission.action_note:
            host_proof_items.append(
                PeerEvidenceReviewSummaryItem(
                    title="Host Proof 정리 및 조정",
                    detail=submission.action_note,
                )
            )

    attendance_stmt = (
        select(func.count(), EventParticipant.event_id)
        .select_from(EventParticipant)
        .where(EventParticipant.event_id == event.id)
        .group_by(EventParticipant.event_id)
    )
    attendance_row = (await session.execute(attendance_stmt)).first()
    participant_count = int(attendance_row[0]) if attendance_row else 0

    review_stmt = (
        select(EventReview, User)
        .join(User, User.id == EventReview.user_id, isouter=True)
        .where(EventReview.event_id == event.id, EventReview.deleted_at.is_(None))
        .order_by(EventReview.created_at.desc(), EventReview.id.desc())
    )
    review_rows = list((await session.execute(review_stmt)).all())
    reviews = [review for review, _user in review_rows]
    positive_reviews = [review for review in reviews if int(review.overall_experience_rating or 0) >= 4]
    positive_ratio = round((len(positive_reviews) / len(reviews)) * 100, 1) if reviews else 0.0
    keyword_counter: Counter[str] = Counter()
    for review in reviews:
        if isinstance(review.atmosphere_keywords, list):
            keyword_counter.update(str(keyword) for keyword in review.atmosphere_keywords if keyword)

    issue_stmt = select(func.count()).select_from(EventLiveIssue).where(
        EventLiveIssue.event_id == event.id,
        EventLiveIssue.category == "NOISE",
        EventLiveIssue.deleted_at.is_(None),
    )
    noise_issue_count = int((await session.execute(issue_stmt)).scalar() or 0)

    participant_signals = [
        PeerEvidenceReviewParticipantSignal(title="참여자 수", value=f"{participant_count}명"),
        PeerEvidenceReviewParticipantSignal(title="긍정 경험", value=f"{positive_ratio:.1f}%", highlight="blue" if positive_ratio >= 80 else None),
    ]
    if keyword_counter:
        participant_signals.append(
            PeerEvidenceReviewParticipantSignal(
                title="반복 언급 키워드",
                value=", ".join(keyword for keyword, _count in keyword_counter.most_common(2)),
            )
        )
    if noise_issue_count:
        participant_signals.append(
            PeerEvidenceReviewParticipantSignal(
                title="소음 신고",
                value=f"{noise_issue_count}건",
                highlight="orange" if noise_issue_count <= 2 else "red",
            )
        )

    review_status = _extract_peer_evidence_review(peer_opinion)
    return PeerEvidenceReviewDetailResponse(
        deliberation_id=deliberation.id,
        event_id=event.id,
        event_title=event.title,
        event_status=event.status,
        requested_at=deliberation.requested_at,
        deadline_at=deliberation.deadline_at,
        review_status_label="제출됨" if submission is not None else "대기중",
        review_status_theme="green" if submission is not None else "gray",
        host_proof_items=host_proof_items,
        participant_signals=participant_signals,
        participant_reviews=[
            PeerEvidenceReviewParticipantReview(
                review_id=review.id,
                user_id=review.user_id,
                reviewer_name=user.nickname if user and user.nickname else None,
                overall_experience_rating=review.overall_experience_rating,
                space_suitability=review.space_suitability,
                atmosphere_keywords=list(review.atmosphere_keywords or []),
                one_line_comment=review.one_line_comment,
                operation_adjustment_feedback=review.operation_adjustment_feedback,
                created_at=review.created_at,
            )
            for review, user in review_rows
        ],
        evidence_submission=_evidence_submission_to_response(submission) if submission else None,
        review_options=_build_peer_evidence_review_options(),
        my_review=review_status,
        can_submit=deliberation.status not in {"COMPLETED", "CANCELLED", "REJECTED"},
    )


def _space_rule_summary(space: Space) -> list[dict]:
    summary: list[dict] = []
    rule_set = _select_space_rule_set_for_display(space)
    admin_rules = rule_set.admin_rules if rule_set and isinstance(rule_set.admin_rules, dict) else {}
    ordered_keys = [key for key in SPACE_RULE_SUMMARY_ORDER if key in admin_rules]
    ordered_keys.extend(key for key in admin_rules.keys() if key not in set(ordered_keys))
    for key in ordered_keys:
        value = admin_rules.get(key)
        if value in (None, "", [], {}):
            continue
        detail = _space_rule_summary_detail(str(key), value)
        if detail:
            summary.append({"title": _space_rule_summary_label(str(key)), "field_key": str(key), "detail": detail})
    if not summary:
        fallback_rules = {
            "operation_hours": getattr(space, "opening_hours_summary", None),
            "min_capacity": getattr(space, "min_capacity", None),
            "max_capacity": getattr(space, "max_capacity", None),
            "entry_method": getattr(space, "entry_method", None),
            "approval_method": getattr(space, "approval_method", None),
        }
        for key, value in fallback_rules.items():
            if value in (None, "", [], {}):
                continue
            detail = _space_rule_summary_detail(key, value)
            if detail:
                summary.append({"title": _space_rule_summary_label(key), "field_key": key, "detail": detail})
    if len(summary) < 5:
        for norm in getattr(space, "norms", []) or []:
            if len(summary) >= 5:
                break
            summary.append({"title": "norm", "detail": norm})
    return summary[:5]


def _event_summary_snapshot(event: Event) -> dict:
    if event.time_slots:
        schedule = ", ".join(event.time_slots)
    elif event.start_time and event.end_time:
        schedule = f"{event.start_time}~{event.end_time}"
    else:
        schedule = event.activity_date
    return {
        "activity": event.title,
        "schedule": schedule,
        "people": f"{event.expected_participants}명",
        "equipment": _display_text(event.equipment_types) or "없음",
        "food_drink": ", ".join(item for item in [event.food_policy, event.alcohol_policy] if item) or "없음",
    }


def _build_deliberation_approval_context(risk_result: dict | None, space: Space) -> dict:
    risk_class = (risk_result or {}).get("risk_class") or "Medium"
    active_rule_set = next((rule_set for rule_set in (space.space_rule_sets or []) if getattr(rule_set, "is_active", True)), None)
    if risk_class == "High":
        return {
            "status": "숙의 필요",
            "approval_type": "Full Deliberation + Civic Endorsement",
            "peer_verification_status": "대기",
            "rule_template": f"SPACE_RULE_SET_{active_rule_set.id}" if active_rule_set else None,
            "self_assessment_completed": True,
        }
    return {
        "status": "조건부 승인",
        "approval_type": "Light Deliberation 또는 Peer Endorsement",
        "peer_verification_status": "대기",
        "rule_template": f"SPACE_RULE_SET_{active_rule_set.id}" if active_rule_set else None,
        "self_assessment_completed": True,
    }


def _format_light_review_remaining(deadline_at: datetime | None) -> tuple[int, str | None]:
    if deadline_at is None:
        return 0, None
    now = datetime.utcnow()
    remaining_seconds = max(0, int((deadline_at.replace(tzinfo=None) - now).total_seconds()))
    hours, remainder = divmod(remaining_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return remaining_seconds, f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _build_public_file_url(file_key: str | None) -> str | None:
    if not isinstance(file_key, str) or not file_key.strip():
        return None
    if file_key.startswith("http://") or file_key.startswith("https://"):
        return file_key
    from app.config.base_config import config

    s3 = S3FileUtil()
    if config.AWS_S3_PUBLIC_BASE_URL:
        return f"{config.AWS_S3_PUBLIC_BASE_URL.rstrip('/')}/{file_key.lstrip('/')}"
    return s3.generate_download_presigned_url(file_key, expires_in=60 * 60 * 12)


def _display_text(value: object) -> str | None:
    if value in (None, "", [], {}):
        return None
    if isinstance(value, (list, tuple, set)):
        items = [str(display_rule_value(item)).strip() for item in value if str(item).strip()]
        return ", ".join(items) if items else None
    return str(display_rule_value(value)).strip() or None


def _summary_value(summary: object, key: str) -> str | None:
    if not isinstance(summary, list):
        return None
    for item in summary:
        if not isinstance(item, dict):
            continue
        if str(item.get("field_key") or "") == key or str(item.get("title") or "") == key:
            return _display_text(item.get("detail"))
    return None


def _active_admin_rules(space: Space) -> dict:
    rule_set = _select_space_rule_set_for_display(space)
    admin_rules = rule_set.admin_rules if rule_set and isinstance(rule_set.admin_rules, dict) else {}
    return admin_rules if isinstance(admin_rules, dict) else {}


def _space_rule_value(space_rule_summary: object, space: Space, key: str) -> str | None:
    summary_value = _summary_value(space_rule_summary, key)
    if summary_value is not None:
        return summary_value
    admin_rules = _active_admin_rules(space)
    value = admin_rules.get(key)
    if value is not None:
        return _display_text(value)
    if key == "operation_hours":
        return _display_text(admin_rules.get("opening_hours") or admin_rules.get("time"))
    if key == "max_capacity":
        raw_capacity = admin_rules.get("capacity")
        capacity = raw_capacity if isinstance(raw_capacity, dict) else {}
        return _display_text(
            admin_rules.get("maximum_capacity")
            or capacity.get("max")
            or capacity.get("maximum")
            or (raw_capacity if not isinstance(raw_capacity, dict) else None)
        )
    return None


def _light_review_current_value(space_rule_summary: object, space: Space, key: str, fallback: str | None = None) -> str | None:
    value = _space_rule_value(space_rule_summary, space, key)
    return value if value is not None else fallback


LIGHT_REVIEW_EN_TEXT: dict[str, str] = {
    "현재 v1.0": "Current v1.0",
    "제안 v1.1": "Proposal v1.1",
    "운영 시간": "Operating hours",
    "이용 시간": "Usage hours",
    "이용 인원": "Participant limit",
    "참여 인원": "Participants",
    "사용 장비": "Equipment",
    "음식 이용": "Food use",
    "식음료": "Food & Beverage",
    "식음료/음주": "Food, drinks, and alcohol",
    "음주 정책": "Alcohol policy",
    "예상 소음": "Expected noise",
    "장비 제한 없음": "No equipment restrictions",
    "음식 정책 없음": "No food policy",
    "음주 정책 없음": "No alcohol policy",
    "소음 기준 없음": "No noise standard",
    "없음": "None",
    "정보 없음": "No information",
    "간단한 다과 허용": "Light snacks allowed",
    "간단한 다과": "Light snacks",
    "반입 금지": "No outside food",
    "음식 반입 금지": "No outside food",
    "식음료 허용": "Food and drinks allowed",
    "음식 조리": "Cooking allowed",
    "음주 금지": "No alcohol",
    "제한적 음주 허용": "Limited alcohol allowed",
    "제한적 음주": "Limited alcohol",
    "음주 허용": "Alcohol allowed",
    "조용함": "Quiet",
    "보통": "Moderate",
    "큼": "Loud",
    "라이브 공연": "Live performance",
    "빔 프로젝터": "Beam projector",
    "무선 마이크": "Wireless microphone",
    "자동 승인": "Instantly approved",
    "조건부 확인": "Conditional review required",
    "숙의 필요": "Deliberation required",
    "간단 조정": "Light adjustment",
    "함께 조정": "Peer adjustment",
    "상시": "Always",
    "대형 무대 음향": "Large stage sound system",
    "공연": "Performance",
    "워크숍": "Workshop",
    "파티": "Party",
    "토론": "Discussion",
    "마켓": "Market",
    "회의": "Meeting",
    "축제": "Festival",
    "독서모임": "Book club",
    "기타": "Other",
    "공간 등록자 확인": "Space owner review",
    "진행중": "In progress",
    "완료": "Completed",
    "제출됨": "Submitted",
    "대기중": "Waiting",
    "공간 규칙 확인 필요": "Space rule review required",
    "식품 안전 기준 확인 필요": "Food safety review required",
    "운영 규모 조정 필요": "Operating scale adjustment required",
    "전력·설비 한도 확인 필요": "Power and facility limit review required",
    "조리 방식/불 사용 제한 확인 필요": "Cooking method and fire-use limit review required",
    "공간 사용에 대한 공동 책임": "Shared responsibility for space use",
    "활동 형태 (이벤트)": "Activity format (event)",
    "활동 주제 민감도 (이벤트)": "Activity topic sensitivity (event)",
    "최대 인원 수 (이벤트)": "Maximum participants (event)",
    "소음·환경 영향 (이벤트 + 공간)": "Noise and environmental impact (event + space)",
    "장비·설비 사용 (이벤트)": "Equipment and facility use (event)",
    "식음료·위생 (공간 + 이벤트)": "Food, drinks, and hygiene (space + event)",
    "참여자 구성 (이벤트)": "Participant composition (event)",
    "보관 방식, 위생 동선, 알레르기/원산지 표기를 확인해야 합니다.": "Storage, hygiene flow, allergen labeling, and origin labeling need to be reviewed.",
    "테이블·동선·위생 관리 부담을 고려해 인원 제한 또는 보조 인력이 필요한지 확인해야 합니다.": "Participant limits or additional staff should be reviewed considering table layout, circulation, and hygiene workload.",
    "전력 사용량, 설치 가능 범위, 냉장/위생 공간과의 충돌 가능성을 확인해야 합니다.": "Power use, installation scope, and possible conflicts with refrigeration or hygiene areas need to be reviewed.",
    "공간 규칙상 허용 범위와 데우기·플레이팅 가능 범위를 확인해야 합니다.": "The allowed scope under space rules and whether heating or plating is permitted need to be reviewed.",
    "같은 공간 기반 피어그룹": "Peer group based on the same space",
    "공간 제공자가 생성한 피어그룹": "Peer group created by the space provider",
    "활성 피어그룹 기본 추천": "Recommended active peer group",
    "이미 가입한 피어그룹": "Peer group you already joined",
    "정원 임박": "Nearly full",
    "이벤트 정보 매칭": "Event information match",
    "검색어 일치": "Search term match",
    "피어그룹": "peer group",
    "공간 운영/숙의 검토를 위한 기본 피어그룹입니다.": "A default peer group for space operations and deliberation review.",
}

def _light_locale(locale: str | None = None, accept_language: str | None = None) -> str:
    return normalize_locale(locale or accept_language)


def _localize_light_text(value: object, locale: str | None = None) -> str | None:
    text = _display_text(value)
    if text is None or normalize_locale(locale) != "en":
        return text
    if text in LIGHT_REVIEW_EN_TEXT:
        return LIGHT_REVIEW_EN_TEXT[text]
    translated = text
    for ko, en in sorted(LIGHT_REVIEW_EN_TEXT.items(), key=lambda item: len(item[0]), reverse=True):
        translated = translated.replace(ko, en)
    translated = re.sub(r"(\d+)\s*명", r"\1 people", translated)
    translated = re.sub(r"(\d+)\s*건", r"\1 cases", translated)
    return translated


def _localize_light_label(value: str, locale: str | None = None) -> str:
    if normalize_locale(locale) != "en":
        return value
    return LIGHT_REVIEW_EN_TEXT.get(value, value)


def _localize_light_payload(value: Any, locale: str | None = None) -> Any:
    if normalize_locale(locale) != "en":
        return value
    if isinstance(value, str):
        return _localize_light_text(value, locale)
    if isinstance(value, list):
        return [_localize_light_payload(item, locale) for item in value]
    if isinstance(value, dict):
        return {key: _localize_light_payload(item, locale) for key, item in value.items()}
    return value


def _event_time_label(event: Event) -> str | None:
    if event.start_time and event.end_time:
        return f"{event.start_time} - {event.end_time}"
    if event.time_slots:
        return _display_text(event.time_slots)
    return None


def _append_light_change_item(
    change_items: list[LightReviewProposalChangeItem],
    changes: list[str],
    *,
    field_key: str,
    label: str,
    current_value: object = None,
    proposed_value: object = None,
    reason: object = None,
    locale: str | None = None,
) -> None:
    current_text = _localize_light_text(current_value, locale)
    proposed_text = _localize_light_text(proposed_value, locale)
    if proposed_text is None and current_text is None:
        return
    response_label = _localize_light_label(label, locale)
    reason_text = _localize_light_text(reason, locale)
    change_items.append(
        LightReviewProposalChangeItem(
            field_key=field_key,
            label=response_label,
            current_value=current_text,
            proposed_value=proposed_text,
            reason=reason_text,
        )
    )
    if proposed_text is None:
        changes.append(f"{response_label}: current {current_text}" if normalize_locale(locale) == "en" else f"{label}: 현재 {current_text}")
    elif current_text is None:
        changes.append(f"{response_label} proposal: {proposed_text}" if normalize_locale(locale) == "en" else f"{label} 제안: {proposed_text}")
    elif current_text == proposed_text:
        changes.append(f"{response_label}: {proposed_text}")
    else:
        changes.append(f"{response_label}: {current_text} -> {proposed_text}")


def _light_adjustment_version_cards(
    deliberation: EventDeliberation,
    space: Space,
    *,
    locale: str | None = None,
) -> tuple[LightReviewProposalVersionCard, LightReviewProposalVersionCard]:
    response_locale = normalize_locale(locale)
    approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
    light_adjustment = approval_context.get("light_adjustment") if isinstance(approval_context.get("light_adjustment"), dict) else {}
    proposer_submission = (
        light_adjustment.get("proposer_submission")
        if isinstance(light_adjustment, dict) and isinstance(light_adjustment.get("proposer_submission"), dict)
        else {}
    )
    proposed_adjustments = proposer_submission.get("proposed_adjustments") if isinstance(proposer_submission.get("proposed_adjustments"), list) else []

    event = deliberation.event
    space_rule_summary = deliberation.space_rule_summary if isinstance(deliberation.space_rule_summary, list) else []

    event_time_label = _event_time_label(event) if event is not None else None
    current_opening_hours = space.opening_hours_summary if getattr(space, "opening_hours", None) else None
    current_opening_hours = current_opening_hours or _space_rule_value(space_rule_summary, space, "operation_hours") or event_time_label
    current_max_capacity = space.max_capacity
    if current_max_capacity is None:
        raw_capacity = _summary_value(space_rule_summary, "max_capacity")
        try:
            current_max_capacity = int(raw_capacity) if raw_capacity is not None else None
        except (TypeError, ValueError):
            current_max_capacity = None
    if current_max_capacity is None:
        raw_capacity = _space_rule_value(space_rule_summary, space, "max_capacity")
        try:
            current_max_capacity = int(raw_capacity) if raw_capacity is not None else None
        except (TypeError, ValueError):
            current_max_capacity = None
    if current_max_capacity is None and event is not None and event.expected_participants is not None:
        current_max_capacity = int(event.expected_participants)
    proposed_opening_hours = current_opening_hours
    proposed_max_capacity = current_max_capacity
    changes: list[str] = []
    change_items: list[LightReviewProposalChangeItem] = []

    for item in proposed_adjustments:
        if not isinstance(item, dict):
            continue
        field_key = item.get("field_key")
        proposed_value = item.get("proposed_value")
        current_value = item.get("current_value")
        reason = item.get("reason")
        if field_key == "opening_hours":
            proposed_opening_hours = proposed_value if isinstance(proposed_value, str) else str(proposed_value)
            _append_light_change_item(
                change_items,
                changes,
                field_key="opening_hours",
                label="운영 시간",
                current_value=current_value or current_opening_hours,
                proposed_value=proposed_opening_hours,
                reason=reason,
                locale=response_locale,
            )
        elif field_key == "max_capacity":
            try:
                proposed_max_capacity = int(proposed_value) if proposed_value is not None else current_max_capacity
            except (TypeError, ValueError):
                proposed_max_capacity = current_max_capacity
            _append_light_change_item(
                change_items,
                changes,
                field_key="max_capacity",
                label="이용 인원",
                current_value=current_value if current_value is not None else current_max_capacity,
                proposed_value=proposed_max_capacity,
                reason=reason,
                locale=response_locale,
            )
        else:
            _append_light_change_item(
                change_items,
                changes,
                field_key=str(field_key or "custom"),
                label=str(item.get("label") or field_key or "기타 항목"),
                current_value=current_value,
                proposed_value=proposed_value,
                reason=reason,
                locale=response_locale,
            )

    # 경량 숙의 생성 직후에는 별도 조정안 PATCH가 아직 없어도 화면이 멈추지 않도록,
    # 이벤트 제안값과 공간 규칙 스냅샷을 기본 비교 항목으로 제공한다.
    if not change_items and event is not None:
        proposed_opening_hours = event_time_label or proposed_opening_hours
        proposed_max_capacity = int(event.expected_participants) if event.expected_participants is not None else proposed_max_capacity
        _append_light_change_item(
            change_items,
            changes,
            field_key="opening_hours",
            label="이용 시간",
            current_value=current_opening_hours,
            proposed_value=proposed_opening_hours,
            locale=response_locale,
        )
        _append_light_change_item(
            change_items,
            changes,
            field_key="expected_participants",
            label="참여 인원",
            current_value=current_max_capacity,
            proposed_value=proposed_max_capacity,
            locale=response_locale,
        )
        _append_light_change_item(
            change_items,
            changes,
            field_key="event_equipment_types",
            label="사용 장비",
            current_value=(
                _light_review_current_value(space_rule_summary, space, "restricted_equipment")
                or _light_review_current_value(space_rule_summary, space, "provided_equipment", "장비 제한 없음")
            ),
            proposed_value=getattr(event, "equipment_types", None),
            locale=response_locale,
        )
        _append_light_change_item(
            change_items,
            changes,
            field_key="food_policy",
            label="음식 이용",
            current_value=_light_review_current_value(space_rule_summary, space, "food_policy", "음식 정책 없음"),
            proposed_value=getattr(event, "food_policy", None),
            locale=response_locale,
        )
        _append_light_change_item(
            change_items,
            changes,
            field_key="alcohol_policy",
            label="음주 정책",
            current_value=_light_review_current_value(space_rule_summary, space, "alcohol_policy", "음주 정책 없음"),
            proposed_value=getattr(event, "alcohol_policy", None),
            locale=response_locale,
        )
        _append_light_change_item(
            change_items,
            changes,
            field_key="event_noise_level",
            label="예상 소음",
            current_value=_light_review_current_value(space_rule_summary, space, "allowed_decibel", "소음 기준 없음"),
            proposed_value=getattr(event, "noise_level", None),
            locale=response_locale,
        )

    current_card = LightReviewProposalVersionCard(
        version_label=_localize_light_label("현재 v1.0", response_locale),
        opening_hours=_localize_light_text(current_opening_hours, response_locale),
        max_capacity=current_max_capacity,
        change_items=[
            LightReviewProposalChangeItem(
                field_key=item.field_key,
                label=item.label,
                current_value=item.current_value,
                proposed_value=None,
                reason=item.reason,
            )
            for item in change_items
        ],
    )
    proposed_card = LightReviewProposalVersionCard(
        version_label=_localize_light_label("제안 v1.1", response_locale),
        opening_hours=_localize_light_text(proposed_opening_hours, response_locale),
        max_capacity=proposed_max_capacity,
        changes=changes,
        change_items=change_items,
    )
    return current_card, proposed_card


def _build_conflict_points(event: Event, risk_result: dict | None) -> list[dict]:
    factors = (risk_result or {}).get("factors", {})
    event_factors = factors.get("event", {}) if isinstance(factors, dict) else {}
    rule_conflicts = event_factors.get("rule_conflicts") or []
    points: list[dict] = []
    for conflict in rule_conflicts:
        points.append({"title": "공간 규칙 확인 필요", "detail": str(conflict)})
    if (event.food_policy or "") in {"음식 조리", "간단한 다과"}:
        points.append({"title": "식품 안전 기준 확인 필요", "detail": "보관 방식, 위생 동선, 알레르기/원산지 표기를 확인해야 합니다."})
    if (event.food_policy or "") == "음식 조리":
        points.append({"title": "조리 방식/불 사용 제한 확인 필요", "detail": "공간 규칙상 허용 범위와 데우기·플레이팅 가능 범위를 확인해야 합니다."})
    if event.expected_participants and event.expected_participants >= 20:
        points.append({"title": "운영 규모 조정 필요", "detail": "테이블·동선·위생 관리 부담을 고려해 인원 제한 또는 보조 인력이 필요한지 확인해야 합니다."})
    if event.equipment_types and any(item in ("조명 장비", "대형 무대 음향") for item in event.equipment_types):
        points.append({"title": "전력·설비 한도 확인 필요", "detail": "전력 사용량, 설치 가능 범위, 냉장/위생 공간과의 충돌 가능성을 확인해야 합니다."})
    deduped = []
    seen = set()
    for point in points:
        key = (point["title"], point["detail"])
        if key not in seen:
            seen.add(key)
            deduped.append(point)
    return deduped[:4]


def _deliberation_locale(deliberation: EventDeliberation | None) -> str:
    snapshot = getattr(deliberation, "event_summary_snapshot", None) if deliberation is not None else None
    if isinstance(snapshot, dict):
        locale = snapshot.get("locale") or snapshot.get("language")
        return normalize_locale(str(locale)) if locale else "ko"
    return "ko"


def _language_hints(locale: str) -> dict[str, str]:
    normalized = normalize_locale(locale)
    return {
        "locale": normalized,
        "language": normalized,
        "output_language": "English" if normalized == "en" else "Korean",
    }


def _fallback_summary_payload(event: Event, approval_context: dict, proposal_content: str, *, locale: str = "ko") -> dict:
    schedule = ", ".join(event.time_slots or []) if event.time_slots else f"{event.start_time or ''}~{event.end_time or ''}".strip("~")
    if normalize_locale(locale) == "en":
        return {
            "status": "FALLBACK",
            "title": f"{event.title} adjustment proposal",
            "summary": {
                "overview": proposal_content,
                "when_where": f"{event.activity_date} {schedule}".strip(),
                "who": f"Expected participants: {event.expected_participants} / participation: {event.participation_mode or 'TBD'}",
                "what": ", ".join(event.categories or []) or event.title,
                "approval": approval_context.get("approval_type"),
            },
            **_language_hints("en"),
        }
    return {
        "status": "FALLBACK",
        "title": f"{event.title} 조정 제안서",
        "summary": {
            "overview": proposal_content,
            "when_where": f"{event.activity_date} {schedule}".strip(),
            "who": f"예상 참여 인원 {event.expected_participants}명 / 참여 방식 {event.participation_mode or '미정'}",
            "what": ", ".join(event.categories or []) or event.title,
            "approval": approval_context.get("approval_type"),
        },
        **_language_hints("ko"),
    }


def _join_label_values(values: list | tuple | None, fallback: str = "") -> str:
    if not values:
        return fallback
    return ", ".join(str(value) for value in values if value is not None and str(value).strip())


def _string_or_none(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_deliberation_title(value: object) -> str | None:
    text = _string_or_none(value)
    if text is None:
        return None
    return text.replace("숙의 제안서", "조정 제안서").replace("숙의제안서", "조정 제안서")


def _normalize_deliberation_summary_payload(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    payload = dict(value)
    normalized_title = _normalize_deliberation_title(payload.get("title"))
    if normalized_title is not None:
        payload["title"] = normalized_title
    return payload


def _build_api_and_d_activity_payload(event: Event, proposal_content: str) -> dict:
    expected_participants = int(event.expected_participants or 0)
    schedule_label = _join_label_values(
        event.time_slots,
        f"{event.start_time}~{event.end_time}".strip("~") if event.start_time and event.end_time else "",
    )
    category_label = _join_label_values(event.categories)
    date_label = event.activity_date or ""
    if event.activity_end_date and event.activity_end_date != event.activity_date:
        date_label = f"{event.activity_date} ~ {event.activity_end_date}".strip()
    description = f"{event.purpose or ''} {event.special_requests or ''} {proposal_content}".strip()
    return {
        "title": str(event.title or ""),
        "date": str(date_label),
        "time_slots": str(schedule_label),
        "participants": str(expected_participants),
        "description": str(description),
        "categories": str(category_label),
        "participation_method": _string_or_none(event.participation_mode),
        "equipment": _string_or_none(_join_label_values(event.equipment_types)),
        "noise_level": _string_or_none(event.noise_level),
        "food_provision": _string_or_none(event.food_policy),
        "alcohol": _string_or_none(event.alcohol_policy),
        "event_purpose": _string_or_none(event.special_requests),
    }


_GENERAL_OPTION_FIELD_ALIASES = {
    "시간": "opening_hours",
    "이용시간": "opening_hours",
    "운영시간": "opening_hours",
    "참가팀": "expected_participants",
    "참여팀": "expected_participants",
    "참여인원": "expected_participants",
    "참가인원": "expected_participants",
    "모집인원": "expected_participants",
    "인원": "expected_participants",
    "이용인원": "expected_participants",
    "최대수용": "expected_participants",
    "장비": "equipment_types",
    "사용장비": "equipment_types",
    "조리방식": "food_policy",
    "식품안전": "food_policy",
    "음식제공": "food_policy",
    "음식이용": "food_policy",
    "음식정책": "food_policy",
    "음주정책": "alcohol_policy",
    "음주": "alcohol_policy",
    "소음": "noise_level",
    "소음관리": "noise_level",
    "예상소음": "noise_level",
    "소음수준": "noise_level",
    "목적": "special_requests",
    "특별요청": "special_requests",
}


def _normalize_general_option_field(raw_field: object) -> str | None:
    if normalize_capacity_field(raw_field):
        return "expected_participants"
    key = str(raw_field or "").strip()
    if not key:
        return None
    compact = key.lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "opening_hours": "opening_hours",
        "operation_hours": "opening_hours",
        "start_time": "opening_hours",
        "end_time": "opening_hours",
        "time": "opening_hours",
        "time_slots": "opening_hours",
        "participants": "expected_participants",
        "expected_participants": "expected_participants",
        "max_capacity": "expected_participants",
        "equipment": "equipment_types",
        "equipment_types": "equipment_types",
        "food": "food_policy",
        "food_policy": "food_policy",
        "food_provision": "food_policy",
        "alcohol": "alcohol_policy",
        "alcohol_policy": "alcohol_policy",
        "noise": "noise_level",
        "noise_level": "noise_level",
        "special_requests": "special_requests",
        "event_purpose": "special_requests",
    }
    if compact in aliases:
        return aliases[compact]
    return _GENERAL_OPTION_FIELD_ALIASES.get(key.replace(" ", ""))


def _event_original_value_for_general_option(event: Event | None, raw_field: object) -> str | None:
    if event is None:
        return None
    field = _normalize_general_option_field(raw_field)
    if field == "opening_hours":
        return _event_time_label(event)
    if field == "expected_participants":
        return f"{int(event.expected_participants)}" if event.expected_participants is not None else None
    if field == "equipment_types":
        return _join_label_values(event.equipment_types, "없음")
    if field == "food_policy":
        return _string_or_none(event.food_policy)
    if field == "alcohol_policy":
        return _string_or_none(event.alcohol_policy)
    if field == "noise_level":
        return _string_or_none(event.noise_level)
    if field == "special_requests":
        return _string_or_none(event.special_requests or event.purpose)
    return None


def _general_option_adjusted_value(item: dict[str, Any]) -> object:
    for key in ("adjusted", "proposed_value", "value", "proposed", "new_value"):
        if key not in item:
            continue
        value = item.get(key)
        if value is not None and not (isinstance(value, str) and not value.strip()):
            return value
    return None


def _general_option_positive_integer(value: object) -> int | None:
    return parse_capacity(value)


def _general_option_event_value(field_key: str, adjusted_value: object) -> object | None:
    """Map an API&D option value only when it matches an event's typed field."""
    value = str(adjusted_value or "").strip()
    if field_key == "expected_participants":
        return _general_option_positive_integer(adjusted_value)
    if field_key == "alcohol_policy":
        if value in {"없음", "제한적 음주", "있음"}:
            return value
        if any(token in value for token in ("맥주", "와인", "제한", "까지만")):
            return "제한적 음주"
    if field_key == "food_policy":
        for policy in ("없음", "간단한 다과", "음식 조리"):
            if policy in value:
                return policy
    if field_key == "noise_level":
        for level in ("조용함", "일반 대화", "음악", "라이브 공연"):
            if level in value:
                return level
    return None


def _prioritize_owner_capacity_suggestion(
    response: dict | str,
    *,
    event: Event,
    submitted_entries: list[tuple[EventDeliberationPeerOpinion, dict]],
) -> dict | str:
    """Keep an explicit owner reduction instead of an AI space-capacity fallback."""
    if not isinstance(response, dict) or response.get("status") != "SUCCESS":
        return response
    owner_id = _space_owner_user_id(event.space)
    targets: set[int] = set()
    for opinion, payload in submitted_entries:
        if opinion.peer_user_id != owner_id:
            continue
        suggestion = str(payload.get("suggestions") or "")
        # Staffing counts and ambiguous ranges are not participant adjustments.
        counts = re.findall(r"(?<![\d.\-])(\d+)\s*명", suggestion)
        if re.search(r"담당|관리자|스태프|자원봉사|않|말아|말고", suggestion):
            continue
        if len(counts) == 1 and re.search(r"\d+\s*명\s*(?:으로|이하로|이하|까지로|까지)?\s*(?:제한|줄여|줄이|감축)", suggestion):
            target = int(counts[0])
            if 0 < target < int(event.expected_participants or 0):
                targets.add(target)
    if len(targets) != 1:
        return response
    option_a = response.get("option_a")
    if not isinstance(option_a, dict):
        return response
    target = targets.pop()
    adjustments = list(option_a.get("adjustments") or [])
    replacement = {"field": "참가 인원", "original": f"{event.expected_participants}명",
                   "adjusted": f"{target}명", "attributed_to": "공간 제공자의 조정 의견"}
    adjustments = [item for item in adjustments if not isinstance(item, dict) or
                   _normalize_general_option_field(item.get("field") or item.get("field_key")) != "expected_participants"]
    return {**response, "option_a": {**option_a, "adjustments": [replacement, *adjustments]}}


def _apply_selected_general_option_adjustments(
    *,
    event: Event,
    selected_option: str,
    deliberate_response: dict | None,
    approval_context: dict[str, Any],
) -> dict[str, Any]:
    """Apply A-option event values and retain rule-exception details for display."""
    previous = approval_context.get("selected_option") if isinstance(approval_context.get("selected_option"), dict) else {}
    previous_applied_raw = previous.get("applied_event_adjustments") if isinstance(previous, dict) else None
    previous_applied = previous_applied_raw if isinstance(previous_applied_raw, dict) else {}
    previous_baseline = previous_applied.get("baseline") if isinstance(previous_applied, dict) else {}
    baseline = dict(previous_baseline) if isinstance(previous_baseline, dict) else {}
    for field_key in ("expected_participants", "alcohol_policy", "food_policy", "noise_level"):
        baseline.setdefault(field_key, getattr(event, field_key))

    result: dict[str, Any] = {"baseline": baseline, "applied": [], "confirmed_conditions": []}
    option_code = str(selected_option or "").strip().upper()
    if option_code != "A":
        for field_key, baseline_value in baseline.items():
            if field_key not in {"expected_participants", "alcohol_policy", "food_policy", "noise_level"}:
                continue
            if getattr(event, field_key) != baseline_value:
                before = getattr(event, field_key)
                setattr(event, field_key, baseline_value)
                result["applied"].append({"field_key": field_key, "before": before, "after": baseline_value, "action": "restored_for_option_b"})
        return result

    try:
        validated_capacity = option_capacity(deliberate_response, "A")
    except CapacityAdjustmentError as error:
        raise HTTPException(status_code=422, detail={"code": str(error), "content": "인원 조정안이 잘못되었거나 서로 충돌합니다."}) from error
    option_a = deliberate_response.get("option_a") if isinstance(deliberate_response, dict) else None
    adjustments = option_a.get("adjustments") if isinstance(option_a, dict) and isinstance(option_a.get("adjustments"), list) else []
    supported_fields = {"expected_participants", "alcohol_policy", "food_policy", "noise_level"}
    for item in adjustments:
        if not isinstance(item, dict):
            continue
        raw_field = item.get("field") or item.get("field_key") or item.get("key") or item.get("label") or item.get("title")
        field_key = _normalize_general_option_field(raw_field)
        adjusted_value = validated_capacity if field_key == "expected_participants" else _general_option_adjusted_value(item)
        if field_key not in supported_fields or adjusted_value is None:
            continue
        original_value = _string_or_none(item.get("original")) or _event_original_value_for_general_option(event, raw_field)
        adjusted_text = _display_text(adjusted_value)
        if not adjusted_text or original_value == adjusted_text:
            continue

        typed_value = _general_option_event_value(field_key, adjusted_value)
        before = getattr(event, field_key)
        if typed_value is not None and before != typed_value:
            setattr(event, field_key, typed_value)
            result["applied"].append({"field_key": field_key, "before": before, "after": typed_value, "action": "applied_option_a"})
        result["confirmed_conditions"].append(
            {
                "field_key": field_key,
                "label": str(raw_field or field_key),
                "original_value": original_value,
                "adjusted_value": adjusted_text,
                "applied_to_event": typed_value is not None,
            }
        )
    return result


def _read_general_option_capacity(response, selected_option):
    try:
        return option_capacity(response, selected_option)
    except CapacityAdjustmentError as error:
        message = (
            "선택한 조정안에 서로 다른 인원 한도가 적혀 있습니다. 최종 인원을 하나로 확정한 조정안이 필요합니다."
            if str(error) == "CAPACITY_ADJUSTMENT_CONFLICT" else "인원 조정안에 최종 인원을 숫자로 입력해 주세요."
        )
        raise HTTPException(422, detail={"code": str(error), "content": message}) from error


async def _validate_general_option_capacity(session, event, selected_option, response):
    if selected_option != "A":
        return
    option = response.get("option_a") if isinstance(response, dict) else None
    if not isinstance(option, dict) or not isinstance(option.get("adjustments"), list):
        raise HTTPException(422, detail={"code": "INVALID_SELECTED_OPTION", "content": "서버에 저장된 선택 조정안을 확인해주세요."})
    target = _read_general_option_capacity(response, selected_option)
    if target is None:
        return
    # This validates one event's owner-approved option, not the space's default rule.
    # Serialize with participation/QR writes before checking existing applications.
    await session.execute(select(Event.id).where(Event.id == event.id).with_for_update())
    occupied = (await session.execute(select(func.coalesce(func.sum(EventParticipant.participant_count), 0)).where(
        EventParticipant.event_id == event.id, EventParticipant.deleted_at.is_(None),
        EventParticipant.application_status.in_(["APPLIED", "APPROVED"]),
    ))).scalar() or 0
    if target < int(occupied):
        raise HTTPException(409, detail={"code": "CAPACITY_BELOW_EXISTING_PARTICIPANTS", "content": "기존 신청 인원보다 정원을 줄일 수 없습니다."})



def _general_deliberation_event_payload(event: Event, *, condition_content: str | None = None, condition_scope: str | None = None) -> dict[str, Any]:
    condition_note = " ".join(part for part in (condition_content, condition_scope) if part).strip()
    special_requests = " ".join(part for part in (event.special_requests, condition_note) if part).strip()
    return {
        "activity_date": event.activity_date,
        "activity_end_date": event.activity_end_date,
        "activity_start_at": event.activity_start_at.isoformat() if event.activity_start_at else None,
        "activity_end_at": event.activity_end_at.isoformat() if event.activity_end_at else None,
        "categories": event.categories or [],
        "equipment_types": event.equipment_types or [],
        "expected_participants": event.expected_participants,
        "purpose": event.purpose or "",
        "participation_mode": event.participation_mode,
        "noise_level": event.noise_level,
        "food_policy": event.food_policy,
        "alcohol_policy": event.alcohol_policy,
        "special_requests": special_requests,
        "start_time": event.start_time,
        "end_time": event.end_time,
        "time_slots": event.time_slots or [],
        "title": event.title,
    }


def _general_deliberation_reverification(event: Event, *, condition_content: str, condition_scope: str, approved_schedule_exception: str | None = None) -> tuple[dict[str, Any], dict[str, Any], bool]:
    payload = _general_deliberation_event_payload(
        event,
        condition_content=condition_content,
        condition_scope=condition_scope,
    )
    risk_result = risk_score_calculator.calculate_risk(payload, frozen_policy_space(event, event.space))
    if not isinstance(risk_result, dict):
        risk_result = {"_request_status": -1, "_response": risk_result}
    policy_result = evaluate_event_policy_checks(frozen_policy_space(event, event.space), payload, approved_schedule_exception=approved_schedule_exception)
    review_result = policy_result.get("review_result") if isinstance(policy_result.get("review_result"), dict) else {}
    risk_class = str(risk_result.get("risk_class") or "").upper()
    passed = risk_class in {"LOW", "MEDIUM"} and review_result.get("status") == "AUTO_PASS"
    return risk_result, policy_result, passed


async def _enqueue_general_deliberation_notification(
    session: AsyncSession,
    *,
    user_id: int,
    deliberation: EventDeliberation,
    event: Event,
    action_code: str,
    title: str,
    body: str,
) -> None:
    await enqueue_push_notification(
        session,
        user_id=int(user_id),
        notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
        category="issue_rule_adjustment",
        action_code=action_code,
        title=title,
        body=body,
        target_endpoint=f"/api/deliberations/{deliberation.id}",
        target_method="GET",
        target_params={"deliberation_id": deliberation.id, "event_id": event.id},
        payload={
            "kind": "general_deliberation",
            "deliberation_id": deliberation.id,
            "event_id": event.id,
            "space_id": event.space_id,
            "action_code": action_code,
        },
    )


async def _notify_general_deliberation_final_result(
    session: AsyncSession,
    *,
    deliberation: EventDeliberation,
    event: Event,
    outcome: str,
) -> None:
    owner_id = _space_owner_user_id(event.space)
    recipients = {int(deliberation.proposer_id)}
    if owner_id is not None:
        recipients.add(owner_id)
    title = "함께조정 결과가 확정되었습니다"
    body = f"{event.title} 이벤트의 함께조정 결과: {outcome}"
    for user_id in sorted(recipients):
        await _enqueue_general_deliberation_notification(
            session,
            user_id=user_id,
            deliberation=deliberation,
            event=event,
            action_code="GENERAL_DELIBERATION_FINALIZED",
            title=title,
            body=body,
        )


def _set_general_deliberation_withdrawn(
    deliberation: EventDeliberation,
    event: Event,
    *,
    now: datetime,
    reason: str,
) -> None:
    approval_context = _approval_context_copy(deliberation)
    approval_context["final_result"] = {
        "outcome": "WITHDRAWN",
        "reason": reason,
        "finalized_at": now.isoformat(),
    }
    deliberation.approval_context = approval_context
    deliberation.status = "CANCELLED"
    deliberation.completed_at = now
    event.status = "cancelled"
    event.lifecycle_status = EVENT_LIFECYCLE_CANCELLED


def _general_deliberation_version_cards(
    *,
    event: Event,
    deliberate_response: dict | None,
    selected_option: str | None,
    locale: str | None = None,
    current_max_capacity_override: int | None = None,
) -> tuple[LightReviewProposalVersionCard, LightReviewProposalVersionCard]:
    response_locale = normalize_locale(locale)
    current_opening_hours = _event_time_label(event)
    current_max_capacity = (
        current_max_capacity_override
        if current_max_capacity_override is not None
        else (int(event.expected_participants) if event.expected_participants is not None else None)
    )
    proposed_opening_hours = current_opening_hours
    proposed_max_capacity = current_max_capacity
    changes: list[str] = []
    change_items: list[LightReviewProposalChangeItem] = []

    option_code = str(selected_option or "").strip().lower()
    option_body = {}
    if option_code in {"a", "b"} and isinstance(deliberate_response, dict):
        if option_code == "a":
            target, error = capacity_preview(deliberate_response, "A")
            if target is not None or error:
                proposed_max_capacity = target
            deliberate_response = normalize_option_capacity(deliberate_response)
        option_body = deliberate_response.get(f"option_{option_code}") if isinstance(deliberate_response.get(f"option_{option_code}"), dict) else {}
    adjustments = option_body.get("adjustments") if isinstance(option_body.get("adjustments"), list) else []

    for item in adjustments:
        if not isinstance(item, dict):
            continue
        raw_field = item.get("field") or item.get("field_key") or item.get("label") or item.get("title") or "조정 항목"
        field_key = _normalize_general_option_field(raw_field) or str(raw_field)
        label = str(raw_field or "조정 항목")
        current_value = _event_original_value_for_general_option(event, raw_field) or _string_or_none(item.get("original"))
        proposed_value = _general_option_adjusted_value(item)
        if proposed_value is None:
            continue
        if field_key == "opening_hours":
            proposed_text = _display_text(proposed_value)
            if proposed_text:
                proposed_opening_hours = proposed_text
        elif field_key == "expected_participants" and option_code != "a":
            parsed_capacity = _general_option_positive_integer(proposed_value)
            if parsed_capacity is not None:
                proposed_max_capacity = parsed_capacity
        _append_light_change_item(
            change_items,
            changes,
            field_key=str(field_key),
            label=label,
            current_value=current_value,
            proposed_value=proposed_value,
            reason=(item.get("reason") or item.get("attributed_to")) if field_key == "expected_participants"
            else (item.get("attributed_to") or item.get("reason")),
            locale=response_locale,
        )

    current_card = LightReviewProposalVersionCard(
        version_label="Current proposal v1.0" if response_locale == "en" else "기존 제안 v1.0",
        opening_hours=_localize_light_text(current_opening_hours, response_locale) if response_locale == "en" else current_opening_hours,
        max_capacity=current_max_capacity,
        change_items=[
            LightReviewProposalChangeItem(
                field_key=item.field_key,
                label=item.label,
                current_value=item.current_value,
                proposed_value=None,
                reason=item.reason,
            )
            for item in change_items
        ],
    )
    proposed_card = LightReviewProposalVersionCard(
        version_label="Proposal v1.1" if response_locale == "en" else "조정 제안 v1.1",
        opening_hours=_localize_light_text(proposed_opening_hours, response_locale) if response_locale == "en" else proposed_opening_hours,
        max_capacity=proposed_max_capacity,
        changes=changes,
        change_items=change_items,
    )
    return current_card, proposed_card


def _build_api_and_d_deliberate_payload(
    event: Event,
    space: Space,
    proposal_content: str,
    *,
    locale: str = "ko",
    external_event_id: str | None = None,
    deliberation_id: int | None = None,
) -> dict:
    payload = {
        "event_id": external_event_id or str(event.id),
        "dml_event_id": str(event.id),
        "space_id": str(space.space_id or space.id),
        **_language_hints(locale),
        "activity": _build_api_and_d_activity_payload(event, proposal_content),
    }
    if deliberation_id is not None:
        payload["deliberation_id"] = str(deliberation_id)
    return payload


async def _summarize_deliberation(event: Event, space: Space, proposer: User, risk_result: dict | None, proposal_content: str, *, locale: str = "ko") -> dict:
    approval_context = _build_deliberation_approval_context(risk_result, space)
    external_space_id = str(space.space_id or space.id)
    payload = {
        "space_id": external_space_id,
        **_language_hints(locale),
        "proposer": {
            "name": proposer.nickname or proposer.email or f"user-{proposer.id}",
            "did_verified": bool(proposer.did_id),
            "vc_verified": bool(proposer.level and proposer.level >= 2),
            "trust_level": f"Level {int(proposer.level or 1)}",
            "trust_score": int(proposer.score or 0),
        },
        "approval": approval_context,
        "activity": _build_api_and_d_activity_payload(event, proposal_content),
    }
    logger.info(
        "API&D deliberation proposal summarize request: event_id=%s payload=%s",
        event.id,
        _log_json(payload),
    )
    status_code, body = await api_and_d_client.summarize_deliberation_proposal(payload)
    logger.info(
        "API&D deliberation proposal summarize response: event_id=%s status=%s body=%s",
        event.id,
        status_code,
        _log_json(body),
    )
    if status_code == 200 and isinstance(body, dict):
        normalized = _normalize_deliberation_summary_payload(body) or body
        if isinstance(normalized, dict):
            normalized.setdefault("locale", normalize_locale(locale))
            normalized.setdefault("language", normalize_locale(locale))
        return normalized
    logger.warning("deliberation summarize fallback: status=%s body=%s", status_code, body)
    return _fallback_summary_payload(event, approval_context, proposal_content, locale=locale)


def _deliberation_to_response(
    deliberation: EventDeliberation,
    *,
    viewer_user_id: int | None = None,
    is_participant: bool = False,
    locale: str | None = None,
    include_reservation_contact: bool = False,
) -> DeliberationResponse:
    response_locale = normalize_locale(locale)
    summary_payload = _normalize_deliberation_summary_payload(deliberation.summary_payload) or {}
    summary = summary_payload.get("summary") if isinstance(summary_payload, dict) else None
    if response_locale == "en":
        summary = _localize_light_payload(summary, response_locale)
    progress = 0.0
    if deliberation.peer_response_target_count > 0:
        progress = round((deliberation.peer_response_count / deliberation.peer_response_target_count) * 100, 1)
    viewer_state = {
        "viewer_role": None,
        "can_submit_light_adjustment": False,
        "can_review_light_adjustment": False,
        "can_submit_provider_decision": False,
        "can_submit_condition_consent": False,
        "can_reject_space_usage": False,
        "next_step_for_viewer": None,
    }
    space_rule_summary = deliberation.space_rule_summary or []
    if viewer_user_id is not None:
        event = getattr(deliberation, "event", None)
        space = getattr(event, "space", None)
        if event is not None and (event.proposal_check_status or "").upper() == "GENERAL_DELIBERATION":
            is_proposer = int(deliberation.proposer_id) == int(viewer_user_id)
            is_owner = space is not None and _is_space_owner(int(viewer_user_id), space)
            can_provider_decide = is_owner and deliberation.status == "PROVIDER_DECISION_PENDING"
            can_condition_consent = is_proposer and deliberation.status == "PROPOSER_CONDITION_PENDING"
            role = "space_owner" if can_provider_decide else "proposer" if is_proposer else "space_owner" if is_owner else "guest"
            if can_provider_decide:
                next_step = "GENERAL_DELIBERATION_PROVIDER_DECISION"
            elif can_condition_consent:
                next_step = "GENERAL_DELIBERATION_CONDITION_CONSENT"
            elif role == "proposer" and deliberation.status in {"REQUESTED", "IN_REVIEW"}:
                next_step = "GENERAL_DELIBERATION_OPTION_SELECTION"
            else:
                next_step = "NONE"
            viewer_state = {
                **viewer_state,
                "viewer_role": role,
                "can_reject_space_usage": _can_space_owner_reject_usage(
                    deliberation=deliberation, event=event, space=space, user_id=viewer_user_id,
                ),
                "can_submit_provider_decision": can_provider_decide,
                "can_submit_condition_consent": can_condition_consent,
                "next_step_for_viewer": next_step,
            }
        else:
            viewer_state = _light_review_viewer_state(
                deliberation=deliberation,
                space=space,
                viewer_user_id=int(viewer_user_id),
                is_participant=is_participant,
            )
    else:
        event = getattr(deliberation, "event", None)
        space = getattr(event, "space", None)
    if not space_rule_summary and space is not None:
        space_rule_summary = _space_rule_summary(space)
    context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
    rejection = context.get("space_usage_rejection", {})
    return DeliberationResponse(
        rejection_stage=rejection.get("stage") if isinstance(rejection, dict) else None,
        rejection_reason=rejection.get("reason") if isinstance(rejection, dict) else None,
        id=deliberation.id,
        event_id=deliberation.event_id,
        space_id=deliberation.space_id,
        reservation_contact=(
            reservation_contact_for_owner(event, space, viewer_user_id)
            if include_reservation_contact and event is not None and viewer_user_id is not None else None
        ),
        proposer_id=deliberation.proposer_id,
        status=deliberation.status,
        risk_score=float(deliberation.risk_score) if deliberation.risk_score is not None else None,
        risk_class=deliberation.risk_class,
        proposal_content=_localize_light_text(deliberation.proposal_content, response_locale) if response_locale == "en" else deliberation.proposal_content,
        requester_notes=_localize_light_text(deliberation.requester_notes, response_locale) if response_locale == "en" else deliberation.requester_notes,
        summary_title=_localize_light_text(_normalize_deliberation_title(deliberation.summary_title), response_locale)
        if response_locale == "en"
        else _normalize_deliberation_title(deliberation.summary_title),
        summary=summary,
        approval_context=_localize_light_payload(deliberation.approval_context, response_locale),
        conflict_points=_localize_light_payload(deliberation.conflict_points or [], response_locale),
        event_summary_snapshot=_localize_light_payload(deliberation.event_summary_snapshot, response_locale),
        space_rule_summary=_localize_light_payload(space_rule_summary, response_locale),
        peer_group_snapshot=_localize_light_payload(deliberation.peer_group_snapshot, response_locale),
        peer_response_target_count=deliberation.peer_response_target_count,
        peer_response_count=deliberation.peer_response_count,
        progress_percentage=progress,
        viewer_role=viewer_state["viewer_role"],
        can_submit_light_adjustment=viewer_state["can_submit_light_adjustment"],
        can_review_light_adjustment=viewer_state["can_review_light_adjustment"],
        can_submit_provider_decision=viewer_state["can_submit_provider_decision"],
        can_submit_condition_consent=viewer_state["can_submit_condition_consent"],
        can_reject_space_usage=viewer_state["can_reject_space_usage"],
        next_step_for_viewer=viewer_state["next_step_for_viewer"],
        requested_at=deliberation.requested_at,
        deadline_at=deliberation.deadline_at,
        completed_at=deliberation.completed_at,
        created_at=deliberation.created_at,
        updated_at=deliberation.updated_at,
    )


def _build_apind_option_cards(
    deliberate_response: dict | None,
    event: Event | None = None,
    *,
    locale: str = "ko",
) -> list[ProposerOptionItem]:
    if not isinstance(deliberate_response, dict):
        return []
    if deliberate_response.get("status") and deliberate_response.get("status") != "SUCCESS":
        return []
    deliberate_response = normalize_option_capacity(deliberate_response)
    option_a = deliberate_response.get("option_a") if isinstance(deliberate_response.get("option_a"), dict) else None
    option_b = deliberate_response.get("option_b") if isinstance(deliberate_response.get("option_b"), dict) else None
    cards: list[ProposerOptionItem] = []
    if option_a:
        details: list[str] = []
        adjustments = option_a.get("adjustments") if isinstance(option_a.get("adjustments"), list) else []
        for item in adjustments:
            if not isinstance(item, dict):
                continue
            field = str(item.get("field") or item.get("field_key") or ("Adjustment item" if normalize_locale(locale) == "en" else "조정 항목"))
            field_label = _localize_light_text(field, locale) if normalize_locale(locale) == "en" else field
            original = _event_original_value_for_general_option(event, field) or _string_or_none(item.get("original"))
            adjusted = str(item.get("adjusted") or "")
            attributed_to = _string_or_none(item.get("attributed_to"))
            reason = _string_or_none(item.get("reason")) if normalize_capacity_field(field) else None
            if normalize_locale(locale) == "en":
                original = _localize_light_text(original, locale)
                adjusted = _localize_light_text(adjusted, locale) or adjusted
                attributed_to = _localize_light_text(attributed_to, locale)
                reason = _localize_light_text(reason, locale)
            detail = f"{field_label}: {original} -> {adjusted}" if original else f"{field_label}: {adjusted}"
            if reason:
                detail = f"{detail} ({reason})"
            if attributed_to:
                detail = f"{detail} ({'basis' if normalize_locale(locale) == 'en' else '근거'}: {attributed_to})"
            details.append(detail)
        cards.append(
            ProposerOptionItem(
                option_code="A",
                title="Option A: Adjust the proposal" if normalize_locale(locale) == "en" else "옵션 A: 제안서 조정",
                description=_string_or_none(option_a.get("description")),
                details=details,
            )
        )
    if option_b:
        details = []
        supports = option_b.get("supports") if isinstance(option_b.get("supports"), list) else []
        for item in supports:
            if not isinstance(item, dict):
                continue
            category = str(item.get("category") or ("Support item" if normalize_locale(locale) == "en" else "지원 항목"))
            content = str(item.get("content") or "")
            if normalize_locale(locale) == "en":
                category = _localize_light_text(category, locale) or category
                content = _localize_light_text(content, locale) or content
            details.append(f"{category}: {content}" if content else category)
        cards.append(
            ProposerOptionItem(
                option_code="B",
                title="Option B: Request community support" if normalize_locale(locale) == "en" else "옵션 B: 커뮤니티 솔루션 요청",
                description=_string_or_none(option_b.get("description")),
                details=details,
            )
        )
    return cards if len(cards) == 2 else []


def _build_option_cards(
    proposal_summary: dict | None,
    ecs_summary: dict | None,
    deliberate_response: dict | None = None,
    event: Event | None = None,
    *,
    locale: str = "ko",
) -> list[ProposerOptionItem]:
    normalized_locale = normalize_locale(locale)
    apind_cards = _build_apind_option_cards(deliberate_response, event, locale=normalized_locale)
    if apind_cards:
        return apind_cards

    proposal_title = (
        str((proposal_summary or {}).get("title") or "")
        or str(((proposal_summary or {}).get("summary") or {}).get("what") or "")
        or ("Proposed adjustment" if normalized_locale == "en" else "제안 조정안")
    )
    ecs_text = str((ecs_summary or {}).get("summary") or "")

    if normalized_locale == "en":
        option_a_details = [
            "Apply conservative adjustments to the original proposal",
            "Limit participants, time, noise, or equipment where needed",
            "Lower risk and increase approval readiness",
        ]
        option_b_details = [
            "Proceed with community and peer support conditions",
            "Add operating support and stronger on-site rules",
            "Preserve the activity intent while applying staged verification",
        ]
    else:
        option_a_details = [
            "기존 제안서 조건을 보수적으로 조정하여 즉시 반영",
            "인원/시간/소음/장비를 제한하는 방향",
            "리스크를 낮추고 승인 가능성을 높이는 선택",
        ]
        option_b_details = [
            "커뮤니티/피어 협력 조건을 유지한 채 실행",
            "운영 보조·현장 규칙 강화를 병행",
            "활동 의도를 살리면서 단계적 검증을 적용",
        ]
    if ecs_text:
        label = "ECS summary" if normalized_locale == "en" else "ECS 요약"
        option_a_details.append(f"{label}: {ecs_text[:120]}")
        option_b_details.append(f"{label}: {ecs_text[:120]}")
    else:
        waiting = "Waiting for the peer opinion aggregate summary" if normalized_locale == "en" else "피어 의견 종합 요약 생성 대기"
        option_a_details.append(waiting)
        option_b_details.append(waiting)

    return [
        ProposerOptionItem(
            option_code="A",
            title=f"Option A: Adjust the proposal ({proposal_title})" if normalized_locale == "en" else f"옵션 A: 제안서 조정 ({proposal_title})",
            description="A conservative adjustment to reduce risk" if normalized_locale == "en" else "리스크를 낮추기 위한 보수적 조정안",
            details=option_a_details,
        ),
        ProposerOptionItem(
            option_code="B",
            title="Option B: Adjust the community acceptance line" if normalized_locale == "en" else "옵션 B: 커뮤니티 수용선 조정",
            description=(
                "Strengthen operating conditions while preserving the core activity intent"
                if normalized_locale == "en"
                else "핵심 활동 의도를 유지하면서 운영 조건을 강화하는 조정안"
            ),
            details=option_b_details,
        ),
    ]


def _approval_context_copy(deliberation: EventDeliberation) -> dict:
    """Return a new JSONB dict so SQLAlchemy persists nested updates."""
    return dict(deliberation.approval_context) if isinstance(deliberation.approval_context, dict) else {}


def _approval_context_child_copy(approval_context: dict, key: str) -> dict:
    value = approval_context.get(key)
    return dict(value) if isinstance(value, dict) else {}


def _is_peer_review_target(member: PeerGroupMember) -> bool:
    return str(member.role or "").upper() != "ADMIN"


def _extract_peer_user_ids_from_snapshot(deliberation: EventDeliberation) -> list[int]:
    snapshot = deliberation.peer_group_snapshot if isinstance(deliberation.peer_group_snapshot, dict) else {}
    groups = snapshot.get("groups") if isinstance(snapshot.get("groups"), list) else []
    group_ids = [item.get("peer_group_id") for item in groups if isinstance(item, dict)]
    valid_group_ids = [int(group_id) for group_id in group_ids if str(group_id).isdigit()]
    return valid_group_ids


async def _finalize_peer_summaries_if_ready(
    session: AsyncSession,
    *,
    deliberation: EventDeliberation,
    trigger_user_id: int,
) -> tuple[bool, dict]:
    # Serialize background/manual aggregation and reload the notification marker.
    deliberation = (await session.execute(
        select(EventDeliberation).where(EventDeliberation.id == deliberation.id).with_for_update().execution_options(populate_existing=True)
    )).scalar_one()
    if deliberation.status not in {"REQUESTED", "IN_REVIEW"}:
        return False, {"skipped_reason": "option_selection_finished"}
    opinions_stmt = select(EventDeliberationPeerOpinion).where(
        EventDeliberationPeerOpinion.deliberation_id == deliberation.id,
        EventDeliberationPeerOpinion.deleted_at.is_(None),
    ).order_by(EventDeliberationPeerOpinion.submitted_at.asc().nulls_last(), EventDeliberationPeerOpinion.id.asc())
    opinions_result = await session.execute(opinions_stmt)
    opinions = list(opinions_result.scalars().all())
    total_required = len(opinions)
    submitted_entries: list[tuple[EventDeliberationPeerOpinion, dict]] = []
    for opinion in opinions:
        if opinion.status != "SUBMITTED":
            continue
        payload = _normalize_json_dict(opinion.submitted_payload)
        if payload:
            submitted_entries.append((opinion, payload))
    submitted = [opinion for opinion, _ in submitted_entries]
    submitted_count = len(submitted)
    deliberation.peer_response_target_count = total_required
    deliberation.peer_response_count = submitted_count
    now_utc = datetime.now(timezone.utc)
    deadline_at = deliberation.deadline_at
    if deadline_at and deadline_at.tzinfo is None:
        deadline_reached = deadline_at <= now_utc.replace(tzinfo=None)
    else:
        deadline_reached = bool(deadline_at and deadline_at <= now_utc)
    ready = (submitted_count == total_required and total_required > 0) or deadline_reached
    if not ready:
        return False, {"total_required": total_required, "submitted_count": submitted_count, "deadline_reached": deadline_reached}

    existing_context = _approval_context_copy(deliberation)
    existing_deliberate = existing_context.get("api_and_d_deliberate") if isinstance(existing_context.get("api_and_d_deliberate"), dict) else {}
    existing_deliberate_body = existing_deliberate.get("response_body") if isinstance(existing_deliberate.get("response_body"), dict) else None
    if existing_context.get("proposer_option_review_ready") and isinstance(existing_deliberate_body, dict) and (
        existing_deliberate_body.get("option_a") or existing_deliberate_body.get("option_b")
    ):
        return True, {
            "total_required": total_required,
            "submitted_count": submitted_count,
            "deadline_reached": deadline_reached,
            "skipped_reason": "options_already_generated",
            "ecs_status_code": (existing_context.get("peer_opinion_aggregate") or {}).get("response_status")
            if isinstance(existing_context.get("peer_opinion_aggregate"), dict)
            else None,
            "deliberate_status_code": existing_deliberate.get("response_status"),
            "deliberate_body": existing_deliberate_body,
        }

    # 1) 제안서 요약 API
    proposer_stmt = select(User).where(User.id == deliberation.proposer_id, User.deleted_at.is_(None))
    proposer_result = await session.execute(proposer_stmt)
    proposer = proposer_result.scalar_one_or_none()
    event_stmt = (
        select(Event)
        .where(Event.id == deliberation.event_id, Event.deleted_at.is_(None))
        .options(selectinload(Event.space).selectinload(Space.space_rule_sets), selectinload(Event.space).selectinload(Space.space_norms).selectinload(SpaceNorm.norm))
    )
    event_result = await session.execute(event_stmt)
    event = event_result.scalar_one_or_none()
    if proposer and event and event.space:
        risk_result = event.risk_assess_result if isinstance(event.risk_assess_result, dict) else {}
        locale = _deliberation_locale(deliberation)
        proposal_summary = await _summarize_deliberation(
            event,
            event.space,
            proposer,
            risk_result,
            deliberation.proposal_content,
            locale=locale,
        )
        if isinstance(proposal_summary, dict):
            deliberation.summary_payload = proposal_summary
            deliberation.summary_title = proposal_summary.get("title") if isinstance(proposal_summary.get("title"), str) else deliberation.summary_title

    # 2) ECS 요약 API
    ecs_payload: dict = {}
    ecs_payloads: list[dict] = []
    ecs_status_code: int | None = None
    ecs_body: dict | str = {"skipped_reason": "no_submitted_opinion"}
    if submitted_entries:
        external_event_id = _api_and_d_deliberation_event_id(deliberation, phase="final")
        peer_name_by_id = await _build_peer_name_map(session, [opinion.peer_user_id for opinion, _ in submitted_entries])
        for index in range(1, len(submitted_entries) + 1):
            entries_to_sync = submitted_entries[:index]
            ecs_payload = _build_api_and_d_ecs_summarize_payload(
                deliberation,
                entries_to_sync,
                peer_name_by_id,
                external_event_id=external_event_id,
            )
            ecs_payloads.append(ecs_payload)
            logger.info(
                "API&D ECS aggregate sync request: deliberation_id=%s event_id=%s submitted=%s/%s replay_index=%s/%s payload=%s",
                deliberation.id,
                deliberation.event_id,
                submitted_count,
                total_required,
                index,
                len(submitted_entries),
                _log_json(ecs_payload, max_len=3000),
            )
            ecs_status_code, ecs_body = await api_and_d_client.summarize_deliberation_ecs(ecs_payload)
            log_fn = logger.info if ecs_status_code and 200 <= int(ecs_status_code) < 300 else logger.warning
            log_fn(
                "API&D ECS aggregate sync response: deliberation_id=%s event_id=%s replay_index=%s/%s status=%s body=%s",
                deliberation.id,
                deliberation.event_id,
                index,
                len(submitted_entries),
                ecs_status_code,
                _log_json(ecs_body, max_len=3000),
            )
            if ecs_status_code is None or not (200 <= int(ecs_status_code) < 300):
                break

    # 3) ECS 요약 이후 APIND A/B 옵션 생성 API
    deliberate_payload: dict = {}
    deliberate_status_code: int | None = None
    deliberate_body: dict | str = {"skipped_reason": "ecs_summary_not_ready"}
    deliberate_space_sync_retry: dict[str, Any] | None = None
    if (
        submitted_entries
        and ecs_status_code is not None
        and 200 <= int(ecs_status_code) < 300
        and event
        and event.space
    ):
        external_event_id = _api_and_d_deliberation_event_id(deliberation, phase="final")
        deliberate_payload = _build_api_and_d_deliberate_payload(
            event,
            event.space,
            deliberation.proposal_content,
            locale=_deliberation_locale(deliberation),
            external_event_id=external_event_id,
            deliberation_id=deliberation.id,
        )
        logger.info(
            "API&D deliberate request: deliberation_id=%s event_id=%s payload=%s",
            deliberation.id,
            deliberation.event_id,
            _log_json(deliberate_payload, max_len=3000),
        )
        deliberate_status_code, deliberate_body = await api_and_d_client.deliberate(deliberate_payload)
        # A completed DML space can temporarily be absent from APIND (for
        # example, after a previous schema validation failure).  Re-sync once
        # and retry the A/B option request so the proposer receives structured
        # adjustments instead of the generic fallback cards.
        if _is_apind_space_not_found(deliberate_status_code, deliberate_body):
            deliberate_space_sync_retry = await sync_space_to_apind(
                int(event.space.id),
                trigger="deliberation_option_space_not_found",
            )
            if deliberate_space_sync_retry.get("success"):
                deliberate_status_code, deliberate_body = await api_and_d_client.deliberate(deliberate_payload)
        log_fn = logger.info if deliberate_status_code and 200 <= int(deliberate_status_code) < 300 else logger.warning
        log_fn(
            "API&D deliberate response: deliberation_id=%s event_id=%s status=%s body=%s",
            deliberation.id,
            deliberation.event_id,
            deliberate_status_code,
            _log_json(deliberate_body, max_len=3000),
        )

    approval_context = _approval_context_copy(deliberation)
    if event is not None and event.space is not None:
        deliberate_body = _prioritize_owner_capacity_suggestion(
            deliberate_body, event=event, submitted_entries=submitted_entries,
        )
    deliberate_body = normalize_option_capacity(deliberate_body)
    approval_context["peer_opinion_aggregate"] = {
        "request_payload": ecs_payload,
        "request_payloads": ecs_payloads,
        "response_status": ecs_status_code,
        "response_body": ecs_body if isinstance(ecs_body, dict) else {"raw": ecs_body},
        "generated_at": now_utc.isoformat(),
    }
    approval_context["api_and_d_deliberate"] = {
        "request_payload": deliberate_payload,
        "response_status": deliberate_status_code,
        "response_body": deliberate_body if isinstance(deliberate_body, dict) else {"raw": deliberate_body},
        "generated_at": now_utc.isoformat(),
    }
    if deliberate_space_sync_retry is not None:
        approval_context["api_and_d_deliberate"]["space_sync_retry"] = deliberate_space_sync_retry
    already_notified = bool(approval_context.get("proposer_option_review_notified_at"))
    approval_context["proposer_option_review_ready"] = True
    if not already_notified:
        approval_context["proposer_option_review_notified_at"] = now_utc.isoformat()
    deliberation.approval_context = approval_context
    deliberation.status = "IN_REVIEW"

    if not already_notified:
        # 제안자 푸시 (D5 진입).
        # 같은 숙의에서 피어 의견 재제출/수동 재처리로 중복 발송되지 않게 1회만 생성한다.
        await enqueue_push_notification(
            session,
            user_id=deliberation.proposer_id,
            notification_type=PushNotificationType.DELIBERATION_REQUESTED,
            category="evidence_package_submission",
            action_code="PROPOSER_OPTION_SELECTION_REQUIRED",
            title="추가 증빙 요청 (피어 요청)",
            body="피어 의견이 도착했습니다. 조정 제안서 요약과 옵션 A/B를 확인해 주세요.",
            target_endpoint=f"/api/deliberations/{deliberation.id}/proposer-review",
            target_method="GET",
            target_params={"deliberation_id": deliberation.id},
            payload={"deliberation_id": deliberation.id, "event_id": deliberation.event_id, "source": "peer_aggregate_ready"},
        )

    return True, {
        "total_required": total_required,
        "submitted_count": submitted_count,
        "ecs_status_code": ecs_status_code,
        "ecs_body": ecs_body if isinstance(ecs_body, dict) else {"raw": ecs_body},
        "deliberate_status_code": deliberate_status_code,
        "deliberate_body": deliberate_body if isinstance(deliberate_body, dict) else {"raw": deliberate_body},
    }


async def _sync_peer_opinions_progress_to_api_and_d(
    session: AsyncSession,
    *,
    deliberation: EventDeliberation,
) -> dict:
    """
    부분 제출(예: 1/2) 단계에서도 API&D가 현재 의견 진행상태를 확인할 수 있도록
    최신 제출 의견 스냅샷을 동기화한다.
    """
    # Progress writes use the same lock so they cannot erase the finalization marker.
    deliberation = (await session.execute(
        select(EventDeliberation).where(EventDeliberation.id == deliberation.id).with_for_update().execution_options(populate_existing=True)
    )).scalar_one()
    if deliberation.status not in {"REQUESTED", "IN_REVIEW"}:
        return {"skipped_reason": "option_selection_finished"}
    opinions_stmt = select(EventDeliberationPeerOpinion).where(
        EventDeliberationPeerOpinion.deliberation_id == deliberation.id,
        EventDeliberationPeerOpinion.deleted_at.is_(None),
    ).order_by(EventDeliberationPeerOpinion.submitted_at.asc().nulls_last(), EventDeliberationPeerOpinion.id.asc())
    opinions_result = await session.execute(opinions_stmt)
    opinions = list(opinions_result.scalars().all())

    total_required = len(opinions)
    submitted_entries: list[tuple[EventDeliberationPeerOpinion, dict]] = []
    for op in opinions:
        if op.status != "SUBMITTED":
            continue
        payload = _normalize_json_dict(op.submitted_payload)
        if payload:
            submitted_entries.append((op, payload))
    submitted_count = len(submitted_entries)

    deliberation.peer_response_target_count = total_required
    deliberation.peer_response_count = submitted_count

    payload: dict = {}
    status_code: int | None = None
    body: dict | str = {"skipped_reason": "no_submitted_opinion"}
    if submitted_entries:
        peer_name_by_id = await _build_peer_name_map(session, [opinion.peer_user_id for opinion, _ in submitted_entries])
        payload = _build_api_and_d_ecs_summarize_payload(
            deliberation,
            submitted_entries,
            peer_name_by_id,
            external_event_id=_api_and_d_deliberation_event_id(deliberation, phase="progress"),
        )
        logger.info(
            "API&D ECS progress sync request: deliberation_id=%s event_id=%s submitted=%s/%s payload=%s",
            deliberation.id,
            deliberation.event_id,
            submitted_count,
            total_required,
            _log_json(payload, max_len=3000),
        )
        status_code, body = await api_and_d_client.summarize_deliberation_ecs(payload)
        log_fn = logger.info if status_code and 200 <= int(status_code) < 300 else logger.warning
        log_fn(
            "API&D ECS progress sync response: deliberation_id=%s event_id=%s status=%s body=%s",
            deliberation.id,
            deliberation.event_id,
            status_code,
            _log_json(body, max_len=3000),
        )

    approval_context = _approval_context_copy(deliberation)
    approval_context["peer_opinion_progress_sync"] = {
        "request_payload": payload,
        "response_status": status_code,
        "response_body": body if isinstance(body, dict) else {"raw": body},
        "submitted_count": submitted_count,
        "total_required": total_required,
        "synced_at": datetime.now(timezone.utc).isoformat(),
    }
    deliberation.approval_context = approval_context

    return {
        "submitted_count": submitted_count,
        "total_required": total_required,
        "status_code": status_code,
    }


async def _run_peer_opinion_post_submit_work(deliberation_id: int, peer_user_id: int) -> None:
    """
    의견 제출 응답을 늦추는 APIND 연동 작업을 응답 이후에 처리한다.
    의견 저장 자체는 submit endpoint에서 먼저 commit하므로 앱 timeout이 나도 중복 제출 상태가 꼬이지 않는다.
    """
    async with AsyncSessionLocal() as session:
        try:
            deliberation_stmt = select(EventDeliberation).where(
                EventDeliberation.id == deliberation_id,
                EventDeliberation.deleted_at.is_(None),
            )
            deliberation_result = await session.execute(deliberation_stmt)
            deliberation = deliberation_result.scalar_one_or_none()
            if deliberation is None:
                logger.warning("Peer opinion post-submit skipped: deliberation not found id=%s", deliberation_id)
                return

            progress_meta = await _sync_peer_opinions_progress_to_api_and_d(
                session,
                deliberation=deliberation,
            )
            await evaluate_award_and_notify_badges(
                session,
                peer_user_id,
                trigger=f"peer_opinion_submitted:{deliberation_id}",
            )
            ready, meta = await _finalize_peer_summaries_if_ready(
                session,
                deliberation=deliberation,
                trigger_user_id=peer_user_id,
            )
            logger.info(
                "Peer opinion post-submit completed: deliberation_id=%s peer_user_id=%s submitted=%s/%s ready=%s progress_sync_status=%s",
                deliberation_id,
                peer_user_id,
                progress_meta.get("submitted_count", meta.get("submitted_count")),
                progress_meta.get("total_required", meta.get("total_required")),
                ready,
                progress_meta.get("status_code"),
            )
            if ready:
                logger.info(
                    "Peer opinion post-submit finalize triggered: deliberation_id=%s ecs_status=%s",
                    deliberation_id,
                    meta.get("ecs_status_code"),
                )
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception(
                "Peer opinion post-submit failed: deliberation_id=%s peer_user_id=%s",
                deliberation_id,
                peer_user_id,
            )


@router.get(
    "/events/{event_id}/peer-group-recommendations",
    response_model=PeerGroupRecommendationListResponse,
    description=(
        "[화면ID: D10_1][화면명: 피어 보증] 이벤트 제안 기준 피어그룹 추천 조회 API. "
        "검색어가 없으면 이벤트 공간에 연결된 활성 피어그룹을 기존 방식으로 자동 추천합니다. "
        "q에 검색어를 보내면 다른 공간의 그룹을 포함한 활성 피어그룹에서 그룹명/설명/주소/태그를 검색합니다. "
        "검색 결과의 id를 숙의 생성 시 peer_group_ids에 전달해 직접 요청할 수 있습니다. "
        "공간 제공자 피어그룹이 없으면 빈 목록을 반환하지만, 일반숙의 생성 시 공간 관리자는 항상 검토 대상에 포함됩니다."
    ),
    openapi_extra={"summary": "이벤트 기준 피어그룹 추천 조회", "x-summary-kr": "이벤트 기준 피어그룹 추천 조회", "x-screen-ids": ["D10_1"]},
)
async def get_event_peer_group_recommendations(
    event_id: int,
    q: str | None = Query(None, description="피어그룹 검색어. 비어 있으면 자동 추천, 검색어가 있으면 전체 활성 피어그룹에서 검색"),
    limit: int = Query(10, ge=1, le=20, description="반환할 최대 그룹 수"),
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    my_user_id = int(user_data["user_id"])
    response_locale = _light_locale(locale, accept_language)
    async for session in get_async_db():
        event_stmt = (
            select(Event)
            .options(selectinload(Event.space))
            .where(Event.id == event_id, Event.deleted_at.is_(None))
        )
        event_result = await session.execute(event_stmt)
        event = event_result.scalar_one_or_none()
        if event is None:
            raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
        if int(event.proposer_id) != my_user_id:
            raise HTTPException(status_code=403, detail={"code": "EVENT_PROPOSER_ONLY", "content": "이벤트 제안자만 피어그룹 추천을 조회할 수 있습니다."})

        space = event.space
        query = (q or "").strip()
        if query:
            searchable = func.concat_ws(
                " ", PeerGroup.group_name, PeerGroup.description, PeerGroup.address, cast(PeerGroup.tags, String),
            )
            result = await session.execute(_active_peer_groups().where(searchable.icontains(query, autoescape=True)))
            groups = result.scalars().all()
        else:
            groups = await _load_space_owner_peer_groups(session, space=space)
        group_ids = [group.id for group in groups]

        members_map: dict[int, list[PeerGroupMember]] = {gid: [] for gid in group_ids}
        if group_ids:
            member_stmt = select(PeerGroupMember).where(
                PeerGroupMember.peer_group_id.in_(group_ids),
                PeerGroupMember.deleted_at.is_(None),
                PeerGroupMember.status == "ACTIVE",
            )
            member_result = await session.execute(member_stmt)
            for member in member_result.scalars().all():
                members_map.setdefault(member.peer_group_id, []).append(member)
        member_nickname_map = await _load_member_nickname_map(session, members_map)

        items: list[PeerGroupRecommendationResponse] = []
        for group in groups:
            candidate = _recommend_peer_group_for_event(
                group=group,
                members=members_map.get(group.id, []),
                my_user_id=my_user_id,
                event=event,
                space=space,
                query=q,
                member_nickname_map=member_nickname_map,
                locale=response_locale,
            )
            items.append(candidate)

        items.sort(
            key=lambda item: (
                -float(item.recommendation_score),
                0 if item.space_id == event.space_id else 1,
                item.group_name.lower(),
            )
        )
        items = items[:limit]
        return PeerGroupRecommendationListResponse(
            event_id=event_id,
            query=q,
            items=items,
            total_count=len(items),
        )
    raise HTTPException(status_code=500, detail={"code": "PEER_GROUP_RECOMMENDATION_FETCH_FAILED", "content": "피어그룹 추천 조회 중 오류가 발생했습니다."})


@router.get(
    "/peer-groups",
    response_model=PeerGroupListResponse,
    description=(
        "[화면ID: D10_1][화면명: 피어그룹 선택] 일반숙의 피어그룹 목록 조회 API. "
        "space_id는 피어그룹의 기반/대표 공간 기준 필터이며, 해당 그룹이 그 공간에만 속한다는 의미는 아닙니다. "
        "같은 피어그룹은 여러 이벤트/숙의 요청에 재사용될 수 있습니다. "
        "응답의 members 배열에는 user_id/role/status와 함께 nickname이 포함됩니다. "
        "space_id 미전달 시 전체 활성 그룹을 반환하며, my_created_only=true로 내가 생성한 피어그룹만 필터링할 수 있습니다."
    ),
    openapi_extra={"summary": "피어그룹 목록 조회", "x-summary-kr": "피어그룹 목록 조회", "x-screen-ids": ["D10_1"]},
)
async def list_peer_groups(
    space_id: int | None = Query(None, description="기반/대표 공간 ID로 필터링(옵션)"),
    my_created_only: bool = Query(False, description="true면 내가 생성한 피어그룹만 반환"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    my_user_id = int(user_data["user_id"])
    async for session in get_async_db():
        groups_stmt = select(PeerGroup).where(PeerGroup.deleted_at.is_(None), PeerGroup.status == "ACTIVE")
        if space_id is not None:
            space_stmt = select(Space).where(Space.id == space_id, Space.deleted_at.is_(None))
            space_result = await session.execute(space_stmt)
            space = space_result.scalar_one_or_none()
            if space is None:
                raise HTTPException(status_code=404, detail={"code": "SPACE_NOT_FOUND", "content": "공간을 찾을 수 없습니다."})
            groups_stmt = groups_stmt.where(PeerGroup.space_id == space_id)
        if my_created_only:
            groups_stmt = groups_stmt.where(PeerGroup.created_by_user_id == my_user_id)
        groups_stmt = groups_stmt.order_by(PeerGroup.id.asc())

        groups_result = await session.execute(groups_stmt)
        groups = list(groups_result.scalars().all())
        group_ids = [g.id for g in groups]

        members_map: dict[int, list[PeerGroupMember]] = {gid: [] for gid in group_ids}
        if group_ids:
            member_stmt = (
                select(PeerGroupMember)
                .where(
                    PeerGroupMember.peer_group_id.in_(group_ids),
                    PeerGroupMember.deleted_at.is_(None),
                    PeerGroupMember.status == "ACTIVE",
                )
            )
            member_result = await session.execute(member_stmt)
            for member in member_result.scalars().all():
                members_map.setdefault(member.peer_group_id, []).append(member)
        member_nickname_map = await _load_member_nickname_map(session, members_map)

        items = [
            _peer_group_to_response(
                group,
                members_map.get(group.id, []),
                my_user_id,
                member_nickname_map,
            )
            for group in groups
        ]
        return PeerGroupListResponse(items=items, total_count=len(items))
    raise HTTPException(status_code=500, detail={"code": "PEER_GROUP_FETCH_FAILED", "content": "피어그룹 조회 중 오류가 발생했습니다."})


@router.get(
    "/peer-groups/{peer_group_id}",
    response_model=PeerGroupResponse,
    description=(
        "[화면ID: PEER-GROUP-DETAIL][화면명: 피어그룹 상세] 피어그룹 단건 상세 조회 API. "
        "초대 딥링크처럼 목록 조회 컨텍스트 없이 특정 피어그룹 ID만 가지고 진입한 화면에서 사용합니다. "
        "응답 shape는 /api/deliberations/peer-groups 목록의 items와 동일하며 members 배열에는 user_id/role/status/nickname이 포함됩니다."
    ),
    openapi_extra={
        "summary": "피어그룹 상세 조회",
        "x-summary-kr": "피어그룹 상세 조회",
        "x-screen-ids": ["PEER-GROUP-DETAIL", "PEER-INV-02"],
    },
)
async def get_peer_group_detail(
    peer_group_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    my_user_id = int(user_data["user_id"])
    async for session in get_async_db():
        group_stmt = select(PeerGroup).where(
            PeerGroup.id == peer_group_id,
            PeerGroup.deleted_at.is_(None),
            PeerGroup.status == "ACTIVE",
        )
        group_result = await session.execute(group_stmt)
        group = group_result.scalar_one_or_none()
        if group is None:
            raise HTTPException(status_code=404, detail={"code": "PEER_GROUP_NOT_FOUND", "content": "피어그룹을 찾을 수 없습니다."})

        return await _peer_group_detail_response(session, group=group, my_user_id=my_user_id)
    raise HTTPException(status_code=500, detail={"code": "PEER_GROUP_DETAIL_FETCH_FAILED", "content": "피어그룹 상세 조회 중 오류가 발생했습니다."})


@router.post(
    "/peer-groups/{peer_group_id}/join-requests",
    response_model=PeerGroupJoinRequestResponse,
    status_code=201,
    description="[화면ID: Peer 신청][화면명: 피어 가입 신청] 피어그룹 가입 신청 API. 생성 시 상태는 PENDING이며, 피어그룹 리더/관리자 승인 대기 상태로 저장됩니다.",
    openapi_extra={"summary": "피어그룹 가입 신청", "x-summary-kr": "피어그룹 가입 신청", "x-screen-ids": ["Peer 신청"]},
)
async def create_peer_group_join_request(
    peer_group_id: int,
    request: PeerGroupJoinRequestCreateRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    my_user_id = int(user_data["user_id"])
    async for session in get_async_db():
        group_stmt = select(PeerGroup).where(PeerGroup.id == peer_group_id, PeerGroup.deleted_at.is_(None), PeerGroup.status == "ACTIVE")
        group_result = await session.execute(group_stmt)
        group = group_result.scalar_one_or_none()
        if group is None:
            raise HTTPException(status_code=404, detail={"code": "PEER_GROUP_NOT_FOUND", "content": "피어그룹을 찾을 수 없습니다."})

        member_stmt = select(PeerGroupMember).where(
            PeerGroupMember.peer_group_id == peer_group_id,
            PeerGroupMember.user_id == my_user_id,
            PeerGroupMember.deleted_at.is_(None),
            PeerGroupMember.status == "ACTIVE",
        )
        member_result = await session.execute(member_stmt)
        if member_result.scalar_one_or_none() is not None:
            raise HTTPException(status_code=409, detail={"code": "PEER_GROUP_ALREADY_MEMBER", "content": "이미 피어그룹 멤버입니다."})

        pending_stmt = (
            select(PeerGroupJoinRequest)
            .where(
                PeerGroupJoinRequest.peer_group_id == peer_group_id,
                PeerGroupJoinRequest.user_id == my_user_id,
                PeerGroupJoinRequest.deleted_at.is_(None),
                PeerGroupJoinRequest.status == "PENDING",
            )
            .order_by(PeerGroupJoinRequest.id.desc())
        )
        pending_result = await session.execute(pending_stmt)
        pending = pending_result.scalar_one_or_none()
        if pending is not None:
            raise HTTPException(status_code=409, detail={"code": "PEER_JOIN_REQUEST_PENDING", "content": "이미 대기 중인 가입 신청이 있습니다."})

        row = PeerGroupJoinRequest(
            peer_group_id=peer_group_id,
            user_id=my_user_id,
            status="PENDING",
            request_type=PEER_JOIN_REQUEST_TYPE,
            requested_role="MEMBER",
            motivation=request.motivation,
            skills=request.skills,
            note=request.note,
        )
        session.add(row)
        await session.flush()

        # 리더/관리자에게 신청 알림
        leader_stmt = select(PeerGroupMember.user_id).where(
            PeerGroupMember.peer_group_id == peer_group_id,
            PeerGroupMember.deleted_at.is_(None),
            PeerGroupMember.status == "ACTIVE",
            PeerGroupMember.role.in_(["LEADER", "ADMIN"]),
        )
        leader_result = await session.execute(leader_stmt)
        leader_user_ids = sorted({int(item) for item in leader_result.scalars().all() if int(item) != my_user_id})
        for leader_user_id in leader_user_ids:
            await enqueue_push_notification(
                session,
                user_id=leader_user_id,
                notification_type=PushNotificationType.SYSTEM_NOTICE,
                title="새 피어그룹 가입 신청",
                body=f"{group.group_name} 그룹에 신규 가입 신청이 접수되었습니다.",
                target_endpoint=f"/api/deliberations/peer-groups/{peer_group_id}/join-requests",
                target_method="GET",
                target_params={"peer_group_id": peer_group_id, "status": "PENDING"},
                action_code="PEER_GROUP_APPLICATION_AVAILABLE",
                payload={"peer_group_id": peer_group_id, "request_id": row.id, "status": "PENDING"},
            )

        await session.commit()
        await session.refresh(row)
        return _join_request_to_response(row, user=None)
    raise HTTPException(status_code=500, detail={"code": "PEER_JOIN_REQUEST_CREATE_FAILED", "content": "가입 신청 중 오류가 발생했습니다."})


@router.get(
    "/peer-groups/{peer_group_id}/join-requests",
    response_model=PeerGroupJoinRequestListResponse,
    description="[화면ID: Peer 신청 관리][화면명: 신규 멤버 승인] 피어그룹 리더/관리자 전용 신청 목록 조회 API.",
    openapi_extra={"summary": "피어그룹 가입 신청 목록 조회", "x-summary-kr": "피어그룹 가입 신청 목록 조회", "x-screen-ids": ["Peer 신청 관리"]},
)
async def list_peer_group_join_requests(
    peer_group_id: int,
    status: Literal["PENDING", "APPROVED", "REJECTED", "ALL"] = Query("PENDING", description="신청 상태 필터"),
    request_type: Literal["JOIN_REQUEST", "INVITATION", "ALL"] = Query("JOIN_REQUEST", description="요청 유형 필터. 기본은 사용자가 직접 신청한 가입 신청만 조회"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        await _require_peer_group_leader(session, peer_group_id=peer_group_id, user_id=int(user_data["user_id"]))

        stmt = select(PeerGroupJoinRequest).where(
            PeerGroupJoinRequest.peer_group_id == peer_group_id,
            PeerGroupJoinRequest.deleted_at.is_(None),
        )
        if status != "ALL":
            stmt = stmt.where(PeerGroupJoinRequest.status == status)
        if request_type != "ALL":
            stmt = stmt.where(PeerGroupJoinRequest.request_type == request_type)
        stmt = stmt.order_by(PeerGroupJoinRequest.created_at.desc(), PeerGroupJoinRequest.id.desc())
        result = await session.execute(stmt)
        rows = list(result.scalars().all())

        applicant_ids = sorted({int(row.user_id) for row in rows})
        user_map: dict[int, User] = {}
        if applicant_ids:
            user_stmt = select(User).where(User.id.in_(applicant_ids), User.deleted_at.is_(None))
            user_result = await session.execute(user_stmt)
            user_map = {int(user.id): user for user in user_result.scalars().all()}

        items = [_join_request_to_response(row, user_map.get(int(row.user_id))) for row in rows]
        return PeerGroupJoinRequestListResponse(items=items, total_count=len(items))
    raise HTTPException(status_code=500, detail={"code": "PEER_JOIN_REQUEST_FETCH_FAILED", "content": "가입 신청 목록 조회 중 오류가 발생했습니다."})


@router.patch(
    "/peer-groups/{peer_group_id}/join-requests/{request_id}",
    response_model=PeerGroupJoinRequestResponse,
    description="[화면ID: Peer 신청 관리][화면명: 신규 멤버 승인] 리더/관리자가 가입 신청을 승인 또는 반려합니다.",
    openapi_extra={"summary": "피어그룹 가입 신청 승인/반려", "x-summary-kr": "피어그룹 가입 신청 승인/반려", "x-screen-ids": ["Peer 신청 관리"]},
)
async def decide_peer_group_join_request(
    peer_group_id: int,
    request_id: int,
    request: PeerGroupJoinRequestDecisionRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    reviewer_user_id = int(user_data["user_id"])
    async for session in get_async_db():
        group = await _require_peer_group_leader(session, peer_group_id=peer_group_id, user_id=reviewer_user_id)

        stmt = select(PeerGroupJoinRequest).where(
            PeerGroupJoinRequest.id == request_id,
            PeerGroupJoinRequest.peer_group_id == peer_group_id,
            PeerGroupJoinRequest.deleted_at.is_(None),
        )
        result = await session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "PEER_JOIN_REQUEST_NOT_FOUND", "content": "가입 신청을 찾을 수 없습니다."})
        if row.status != "PENDING":
            raise HTTPException(status_code=409, detail={"code": "PEER_JOIN_REQUEST_ALREADY_DECIDED", "content": "이미 처리된 가입 신청입니다."})
        if getattr(row, "request_type", PEER_JOIN_REQUEST_TYPE) == PEER_INVITATION_REQUEST_TYPE:
            raise HTTPException(status_code=409, detail={"code": "PEER_INVITATION_ACCEPT_REQUIRED", "content": "피어그룹 초대는 초대받은 사용자가 직접 수락해야 합니다."})

        row.review_comment = request.review_comment
        row.reviewed_by_user_id = reviewer_user_id
        row.reviewed_at = datetime.utcnow()

        if request.decision == "APPROVE":
            row.status = "APPROVED"
            await _grant_peer_group_membership(
                session,
                group=group,
                user_id=int(row.user_id),
                role=getattr(row, "requested_role", "MEMBER") or "MEMBER",
            )
            await _sync_peer_group_member_snapshot(session, group)
        else:
            row.status = "REJECTED"

        await enqueue_push_notification(
            session,
            user_id=int(row.user_id),
            notification_type=PushNotificationType.SYSTEM_NOTICE,
            title="피어그룹 가입 신청 결과",
            body="가입 신청이 승인되었습니다." if row.status == "APPROVED" else "가입 신청이 반려되었습니다.",
            action_code="PEER_GROUP_APPLICATION_RESULT",
            target_endpoint=f"/api/deliberations/peer-groups/{peer_group_id}/join-requests",
            target_method="GET",
            target_params={"peer_group_id": peer_group_id},
            payload={"peer_group_id": peer_group_id, "request_id": row.id, "status": row.status},
        )

        await session.commit()

        applicant_stmt = select(User).where(User.id == row.user_id, User.deleted_at.is_(None))
        applicant_result = await session.execute(applicant_stmt)
        applicant = applicant_result.scalar_one_or_none()
        return _join_request_to_response(row, applicant)
    raise HTTPException(status_code=500, detail={"code": "PEER_JOIN_REQUEST_DECIDE_FAILED", "content": "가입 신청 처리 중 오류가 발생했습니다."})


@router.get(
    "/peer-groups/{peer_group_id}/join-requests/{request_id}/me",
    response_model=PeerGroupInvitationDetailResponse,
    description="[화면ID: PEER-INV-02][화면명: 피어그룹 초대 상세] 초대받은 사용자가 알림에서 진입했을 때 피어그룹 초대 상세 화면을 조회합니다.",
    openapi_extra={"summary": "내 피어그룹 초대 상세 조회", "x-summary-kr": "내 피어그룹 초대 상세 조회", "x-screen-ids": ["PEER-INV-02"]},
)
async def get_my_peer_group_invitation(
    peer_group_id: int,
    request_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    my_user_id = int(user_data["user_id"])
    async for session in get_async_db():
        group_stmt = select(PeerGroup).where(PeerGroup.id == peer_group_id, PeerGroup.deleted_at.is_(None), PeerGroup.status == "ACTIVE")
        group_result = await session.execute(group_stmt)
        group = group_result.scalar_one_or_none()
        if group is None:
            raise HTTPException(status_code=404, detail={"code": "PEER_GROUP_NOT_FOUND", "content": "피어그룹을 찾을 수 없습니다."})

        stmt = select(PeerGroupJoinRequest).where(
            PeerGroupJoinRequest.id == request_id,
            PeerGroupJoinRequest.peer_group_id == peer_group_id,
            PeerGroupJoinRequest.user_id == my_user_id,
            PeerGroupJoinRequest.deleted_at.is_(None),
        )
        result = await session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None or getattr(row, "request_type", PEER_JOIN_REQUEST_TYPE) != PEER_INVITATION_REQUEST_TYPE:
            raise HTTPException(status_code=404, detail={"code": "PEER_INVITATION_NOT_FOUND", "content": "피어그룹 초대를 찾을 수 없습니다."})

        return await _peer_group_invitation_detail_response(
            session,
            group=group,
            invitation=row,
            my_user_id=my_user_id,
        )
    raise HTTPException(status_code=500, detail={"code": "PEER_INVITATION_FETCH_FAILED", "content": "피어그룹 초대 조회 중 오류가 발생했습니다."})


@router.patch(
    "/peer-groups/{peer_group_id}/join-requests/{request_id}/me",
    response_model=PeerGroupJoinRequestResponse,
    description="[화면ID: PEER-INV-03/PEER-INV-04][화면명: 피어그룹 초대 응답] 초대받은 사용자가 직접 초대를 수락 또는 거절합니다. 수락 시점에만 활성 멤버로 등록됩니다.",
    openapi_extra={"summary": "피어그룹 초대 수락/거절", "x-summary-kr": "피어그룹 초대 수락/거절", "x-screen-ids": ["PEER-INV-03", "PEER-INV-04"]},
)
async def decide_my_peer_group_invitation(
    peer_group_id: int,
    request_id: int,
    request: PeerGroupInvitationDecisionRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    my_user_id = int(user_data["user_id"])
    async for session in get_async_db():
        group_stmt = select(PeerGroup).where(PeerGroup.id == peer_group_id, PeerGroup.deleted_at.is_(None), PeerGroup.status == "ACTIVE")
        group_result = await session.execute(group_stmt)
        group = group_result.scalar_one_or_none()
        if group is None:
            raise HTTPException(status_code=404, detail={"code": "PEER_GROUP_NOT_FOUND", "content": "피어그룹을 찾을 수 없습니다."})

        stmt = select(PeerGroupJoinRequest).where(
            PeerGroupJoinRequest.id == request_id,
            PeerGroupJoinRequest.peer_group_id == peer_group_id,
            PeerGroupJoinRequest.user_id == my_user_id,
            PeerGroupJoinRequest.deleted_at.is_(None),
        )
        result = await session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None or getattr(row, "request_type", PEER_JOIN_REQUEST_TYPE) != PEER_INVITATION_REQUEST_TYPE:
            raise HTTPException(status_code=404, detail={"code": "PEER_INVITATION_NOT_FOUND", "content": "피어그룹 초대를 찾을 수 없습니다."})
        if row.status != "PENDING":
            raise HTTPException(status_code=409, detail={"code": "PEER_INVITATION_ALREADY_DECIDED", "content": "이미 처리된 피어그룹 초대입니다."})

        row.review_comment = request.review_comment
        row.reviewed_by_user_id = my_user_id
        row.reviewed_at = datetime.utcnow()

        if request.decision == "ACCEPT":
            row.status = "APPROVED"
            await _grant_peer_group_membership(
                session,
                group=group,
                user_id=my_user_id,
                role=getattr(row, "requested_role", "MEMBER") or "MEMBER",
            )
            await _sync_peer_group_member_snapshot(session, group)
        else:
            row.status = "REJECTED"

        inviter_id = int(row.invited_by_user_id) if row.invited_by_user_id else None
        group_space_owner_id = await _peer_group_space_owner_user_id(session, group)
        should_notify_inviter = inviter_id is not None and inviter_id != group_space_owner_id
        if should_notify_inviter:
            await enqueue_push_notification(
                session,
                user_id=inviter_id,
                notification_type=PushNotificationType.SYSTEM_NOTICE,
                title="피어그룹 초대 응답",
                body=f"{group.group_name} 초대가 수락되었습니다." if row.status == "APPROVED" else f"{group.group_name} 초대가 거절되었습니다.",
                action_code="PEER_GROUP_INVITATION_RESPONSE",
                target_endpoint=f"/api/deliberations/peer-groups/{peer_group_id}/join-requests",
                target_method="GET",
                target_params={"peer_group_id": peer_group_id, "status": row.status},
                payload={
                    "peer_group_id": peer_group_id,
                    "request_id": row.id,
                    "request_type": PEER_INVITATION_REQUEST_TYPE,
                    "status": row.status,
                },
            )

        await session.commit()
        user_stmt = select(User).where(User.id == row.user_id, User.deleted_at.is_(None))
        user_result = await session.execute(user_stmt)
        return _join_request_to_response(row, user_result.scalar_one_or_none())
    raise HTTPException(status_code=500, detail={"code": "PEER_INVITATION_DECIDE_FAILED", "content": "피어그룹 초대 응답 처리 중 오류가 발생했습니다."})


@router.get(
    "/peer-groups/{peer_group_id}/users/search",
    response_model=PeerGroupUserCandidateListResponse,
    description="[화면ID: Peer 그룹 멤버 관리][화면명: 멤버 초대 검색] 초대 대상 사용자 검색 API. 이름(nickname) 또는 이메일(email) LIKE 검색으로, 현재 그룹 미소속 + 회원가입 완료(ACTIVE) 사용자만 반환합니다.",
    openapi_extra={"summary": "피어그룹 초대 대상 검색", "x-summary-kr": "피어그룹 초대 대상 검색", "x-screen-ids": ["Peer 그룹 멤버 관리"]},
)
async def search_peer_group_users(
    peer_group_id: int,
    q: str = Query(..., min_length=1, description="검색어(이름 또는 이메일)"),
    limit: int = Query(20, ge=1, le=100),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        await _require_peer_group_leader(session, peer_group_id=peer_group_id, user_id=int(user_data["user_id"]))

        member_stmt = select(PeerGroupMember.user_id).where(
            PeerGroupMember.peer_group_id == peer_group_id,
            PeerGroupMember.deleted_at.is_(None),
            PeerGroupMember.status == "ACTIVE",
        )
        member_result = await session.execute(member_stmt)
        existing_member_ids = [int(user_id) for user_id in member_result.scalars().all()]

        pending_invite_stmt = select(PeerGroupJoinRequest.user_id).where(
            PeerGroupJoinRequest.peer_group_id == peer_group_id,
            PeerGroupJoinRequest.deleted_at.is_(None),
            PeerGroupJoinRequest.status == "PENDING",
        )
        pending_invite_result = await session.execute(pending_invite_stmt)
        existing_member_ids.extend(int(user_id) for user_id in pending_invite_result.scalars().all())

        user_stmt = (
            select(User)
            .where(
                User.deleted_at.is_(None),
                User.status == UserStatus.ACTIVE,
                or_(User.nickname.ilike(f"%{q}%"), User.email.ilike(f"%{q}%")),
            )
            .order_by(User.id.asc())
            .limit(limit)
        )
        if existing_member_ids:
            user_stmt = user_stmt.where(User.id.notin_(existing_member_ids))

        user_result = await session.execute(user_stmt)
        users = user_result.scalars().all()
        items = [
            PeerGroupUserCandidateResponse(
                user_id=user.id,
                nickname=user.nickname,
                email=user.email,
            )
            for user in users
        ]
        return PeerGroupUserCandidateListResponse(items=items, total_count=len(items))
    raise HTTPException(status_code=500, detail={"code": "PEER_GROUP_USER_SEARCH_FAILED", "content": "초대 대상 검색 중 오류가 발생했습니다."})


@router.post(
    "/peer-groups/{peer_group_id}/members",
    response_model=PeerGroupMemberBulkAddResponse,
    status_code=201,
    description="[화면ID: Peer 그룹 멤버 관리][화면명: 멤버 초대] 피어그룹 멤버 다건 초대 API. user_ids 배열로 초대 요청을 생성하며, 초대받은 사용자가 수락해야 활성 멤버로 등록됩니다.",
    openapi_extra={"summary": "피어그룹 멤버 다건 초대", "x-summary-kr": "피어그룹 멤버 다건 초대", "x-screen-ids": ["Peer 그룹 멤버 관리"]},
)
async def add_peer_group_members(
    peer_group_id: int,
    request: PeerGroupMemberBulkAddRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        group = await _require_peer_group_leader(session, peer_group_id=peer_group_id, user_id=int(user_data["user_id"]))

        requested_user_ids = sorted({int(user_id) for user_id in request.user_ids if int(user_id) > 0})
        if not requested_user_ids:
            return PeerGroupMemberBulkAddResponse(peer_group_id=peer_group_id, added_user_ids=[], invited_user_ids=[], skipped_user_ids=[], total_member_count=group.current_member_count or 0)

        existing_stmt = select(PeerGroupMember.user_id).where(
            PeerGroupMember.peer_group_id == peer_group_id,
            PeerGroupMember.deleted_at.is_(None),
            PeerGroupMember.status == "ACTIVE",
        )
        existing_result = await session.execute(existing_stmt)
        existing_user_ids = {int(user_id) for user_id in existing_result.scalars().all()}

        pending_stmt = select(PeerGroupJoinRequest.user_id).where(
            PeerGroupJoinRequest.peer_group_id == peer_group_id,
            PeerGroupJoinRequest.deleted_at.is_(None),
            PeerGroupJoinRequest.status == "PENDING",
        )
        pending_result = await session.execute(pending_stmt)
        pending_user_ids = {int(user_id) for user_id in pending_result.scalars().all()}

        valid_user_stmt = select(User.id).where(
            User.id.in_(requested_user_ids),
            User.deleted_at.is_(None),
            User.status == UserStatus.ACTIVE,
        )
        valid_user_result = await session.execute(valid_user_stmt)
        valid_user_ids = {int(user_id) for user_id in valid_user_result.scalars().all()}

        invited_user_ids: list[int] = []
        skipped_user_ids: list[int] = []
        for target_user_id in requested_user_ids:
            if target_user_id not in valid_user_ids or target_user_id in existing_user_ids or target_user_id in pending_user_ids:
                skipped_user_ids.append(target_user_id)
                continue
            invitation = await _create_peer_group_invitation(
                session,
                group=group,
                target_user_id=target_user_id,
                invited_by_user_id=int(user_data["user_id"]),
                role=request.role or "MEMBER",
            )
            if invitation is None:
                skipped_user_ids.append(target_user_id)
                continue
            invited_user_ids.append(target_user_id)

        await session.flush()

        await session.commit()

        return PeerGroupMemberBulkAddResponse(
            peer_group_id=peer_group_id,
            added_user_ids=[],
            invited_user_ids=invited_user_ids,
            skipped_user_ids=skipped_user_ids,
            total_member_count=group.current_member_count or 0,
        )
    raise HTTPException(status_code=500, detail={"code": "PEER_GROUP_MEMBER_ADD_FAILED", "content": "피어그룹 멤버 등록 중 오류가 발생했습니다."})


@router.post(
    "/peer-groups/{peer_group_id}/members/single",
    response_model=PeerGroupMemberSingleAddResponse,
    status_code=201,
    description="[화면ID: Peer 그룹 멤버 관리][화면명: 멤버 단건 초대/역할 지정] 피어그룹 멤버 단건 초대 API. 역할(ADMIN/LEADER/MEMBER)을 지정해 초대하며, 초대받은 사용자가 수락해야 활성 멤버로 등록됩니다.",
    openapi_extra={"summary": "피어그룹 멤버 단건 초대", "x-summary-kr": "피어그룹 멤버 단건 초대", "x-screen-ids": ["Peer 그룹 멤버 관리"]},
)
async def add_peer_group_member_single(
    peer_group_id: int,
    request: PeerGroupMemberSingleAddRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        group = await _require_peer_group_leader(session, peer_group_id=peer_group_id, user_id=int(user_data["user_id"]))

        user_stmt = select(User).where(
            User.id == int(request.user_id),
            User.deleted_at.is_(None),
            User.status == UserStatus.ACTIVE,
        )
        user_result = await session.execute(user_stmt)
        user = user_result.scalar_one_or_none()
        if user is None:
            raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "content": "회원가입 완료(ACTIVE) 사용자를 찾을 수 없습니다."})

        existing_stmt = select(PeerGroupMember).where(
            PeerGroupMember.peer_group_id == peer_group_id,
            PeerGroupMember.user_id == int(request.user_id),
            PeerGroupMember.deleted_at.is_(None),
        )
        existing_result = await session.execute(existing_stmt)
        existing = existing_result.scalar_one_or_none()
        if existing is not None and existing.status == "ACTIVE":
            raise HTTPException(status_code=409, detail={"code": "PEER_GROUP_MEMBER_ALREADY_EXISTS", "content": "이미 피어그룹에 등록된 멤버입니다."})

        pending_stmt = select(PeerGroupJoinRequest).where(
            PeerGroupJoinRequest.peer_group_id == peer_group_id,
            PeerGroupJoinRequest.user_id == int(request.user_id),
            PeerGroupJoinRequest.deleted_at.is_(None),
            PeerGroupJoinRequest.status == "PENDING",
        )
        pending_result = await session.execute(pending_stmt)
        if pending_result.scalar_one_or_none() is not None:
            raise HTTPException(status_code=409, detail={"code": "PEER_GROUP_INVITATION_PENDING", "content": "이미 대기 중인 피어그룹 초대/신청이 있습니다."})

        await _create_peer_group_invitation(
            session,
            group=group,
            target_user_id=int(request.user_id),
            invited_by_user_id=int(user_data["user_id"]),
            role=request.role,
        )

        await session.flush()
        await session.commit()

        return PeerGroupMemberSingleAddResponse(
            peer_group_id=peer_group_id,
            user_id=int(request.user_id),
            role=request.role,
            status="PENDING",
            total_member_count=group.current_member_count or 0,
        )
    raise HTTPException(status_code=500, detail={"code": "PEER_GROUP_MEMBER_ADD_FAILED", "content": "피어그룹 멤버 단건 등록 중 오류가 발생했습니다."})


@router.delete(
    "/peer-groups/{peer_group_id}",
    response_model=PeerGroupDeleteResponse,
    description="[화면ID: Peer 상세][화면명: 그룹 삭제] 피어그룹 삭제 API. 생성자 또는 피어그룹 관리자만 삭제할 수 있으며 soft delete 처리합니다.",
    openapi_extra={"summary": "피어그룹 삭제", "x-summary-kr": "피어그룹 삭제", "x-screen-ids": ["Peer 상세"]},
)
async def delete_peer_group(
    peer_group_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        group = await _require_peer_group_leader(session, peer_group_id=peer_group_id, user_id=int(user_data["user_id"]))

        now = datetime.utcnow()
        group.status = "DELETED"
        group.deleted_at = now
        group.current_member_count = 0
        group.member_ids = {"user_ids": []}

        member_stmt = select(PeerGroupMember).where(
            PeerGroupMember.peer_group_id == peer_group_id,
            PeerGroupMember.deleted_at.is_(None),
        )
        member_result = await session.execute(member_stmt)
        for member in member_result.scalars().all():
            member.status = "REMOVED"
            member.deleted_at = now

        join_request_stmt = select(PeerGroupJoinRequest).where(
            PeerGroupJoinRequest.peer_group_id == peer_group_id,
            PeerGroupJoinRequest.deleted_at.is_(None),
        )
        join_request_result = await session.execute(join_request_stmt)
        for join_request in join_request_result.scalars().all():
            join_request.deleted_at = now
            if join_request.status == "PENDING":
                join_request.status = "REJECTED"
                join_request.review_comment = join_request.review_comment or "피어그룹이 삭제되어 자동 종료되었습니다."
                join_request.reviewed_by_user_id = int(user_data["user_id"])
                join_request.reviewed_at = now

        await session.commit()
        return PeerGroupDeleteResponse(peer_group_id=peer_group_id, deleted=True)
    raise HTTPException(status_code=500, detail={"code": "PEER_GROUP_DELETE_FAILED", "content": "피어그룹 삭제 중 오류가 발생했습니다."})


@router.delete(
    "/peer-groups/{peer_group_id}/members/{member_user_id}",
    response_model=PeerGroupMemberRemoveResponse,
    description="[화면ID: Peer 그룹 멤버 관리][화면명: 그룹에서 제외하기] 피어그룹 멤버 제외 API. 대상 멤버를 비활성(soft delete) 처리합니다.",
    openapi_extra={"summary": "피어그룹 멤버 제외", "x-summary-kr": "피어그룹 멤버 제외", "x-screen-ids": ["Peer 그룹 멤버 관리"]},
)
async def remove_peer_group_member(
    peer_group_id: int,
    member_user_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        group = await _require_peer_group_leader(session, peer_group_id=peer_group_id, user_id=int(user_data["user_id"]))

        if int(user_data["user_id"]) == int(member_user_id):
            raise HTTPException(status_code=400, detail={"code": "PEER_GROUP_SELF_REMOVE_NOT_ALLOWED", "content": "관리자 본인은 이 API로 제외할 수 없습니다."})

        member_stmt = select(PeerGroupMember).where(
            PeerGroupMember.peer_group_id == peer_group_id,
            PeerGroupMember.user_id == int(member_user_id),
            PeerGroupMember.deleted_at.is_(None),
            PeerGroupMember.status == "ACTIVE",
        )
        member_result = await session.execute(member_stmt)
        member = member_result.scalar_one_or_none()
        if member is None:
            raise HTTPException(status_code=404, detail={"code": "PEER_GROUP_MEMBER_NOT_FOUND", "content": "해당 멤버를 찾을 수 없습니다."})

        member.status = "REMOVED"
        member.deleted_at = datetime.utcnow()
        await session.flush()

        total_member_count = await _sync_peer_group_member_snapshot(session, group)
        await session.commit()

        return PeerGroupMemberRemoveResponse(
            peer_group_id=peer_group_id,
            user_id=int(member_user_id),
            removed=True,
            total_member_count=total_member_count,
        )
    raise HTTPException(status_code=500, detail={"code": "PEER_GROUP_MEMBER_REMOVE_FAILED", "content": "피어그룹 멤버 제외 중 오류가 발생했습니다."})


@router.get(
    "/peer-groups/{peer_group_id}/users/recommendations",
    response_model=PeerGroupUserCandidateListResponse,
    description="[화면ID: Peer 그룹 멤버 관리][화면명: 초대 추천 리스트] 현재 피어그룹에 속하지 않은 회원가입 완료(ACTIVE) 사용자 중 랜덤으로 기본 5명을 반환합니다.",
    openapi_extra={"summary": "피어그룹 초대 추천", "x-summary-kr": "피어그룹 초대 추천", "x-screen-ids": ["Peer 그룹 멤버 관리"]},
)
async def recommend_peer_group_users(
    peer_group_id: int,
    limit: int = Query(5, ge=1, le=20),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        await _require_peer_group_leader(session, peer_group_id=peer_group_id, user_id=int(user_data["user_id"]))

        member_stmt = select(PeerGroupMember.user_id).where(
            PeerGroupMember.peer_group_id == peer_group_id,
            PeerGroupMember.deleted_at.is_(None),
            PeerGroupMember.status == "ACTIVE",
        )
        member_result = await session.execute(member_stmt)
        existing_member_ids = [int(user_id) for user_id in member_result.scalars().all()]

        pending_invite_stmt = select(PeerGroupJoinRequest.user_id).where(
            PeerGroupJoinRequest.peer_group_id == peer_group_id,
            PeerGroupJoinRequest.deleted_at.is_(None),
            PeerGroupJoinRequest.status == "PENDING",
        )
        pending_invite_result = await session.execute(pending_invite_stmt)
        existing_member_ids.extend(int(user_id) for user_id in pending_invite_result.scalars().all())

        user_stmt = (
            select(User)
            .where(
                User.deleted_at.is_(None),
                User.status == UserStatus.ACTIVE,
            )
            .order_by(func.random())
            .limit(limit)
        )
        if existing_member_ids:
            user_stmt = user_stmt.where(User.id.notin_(existing_member_ids))

        user_result = await session.execute(user_stmt)
        users = user_result.scalars().all()
        items = [
            PeerGroupUserCandidateResponse(
                user_id=user.id,
                nickname=user.nickname,
                email=user.email,
            )
            for user in users
        ]
        return PeerGroupUserCandidateListResponse(items=items, total_count=len(items))
    raise HTTPException(status_code=500, detail={"code": "PEER_GROUP_USER_RECOMMEND_FAILED", "content": "추천 사용자 조회 중 오류가 발생했습니다."})


@router.post(
    "/peer-groups",
    response_model=PeerGroupResponse,
    status_code=201,
    description=(
        "[화면ID: D10_1][화면명: 피어그룹 등록] 일반숙의용 피어그룹 생성 API. "
        "space_id는 선택값이며, 전달 시 해당 공간의 등록자만 생성할 수 있습니다. "
        "이 값은 피어그룹의 기반/대표 공간을 뜻하며, 생성된 피어그룹은 다른 이벤트/숙의 요청에도 재사용할 수 있습니다."
    ),
    openapi_extra={"summary": "피어그룹 생성", "x-summary-kr": "피어그룹 생성", "x-screen-ids": ["D10_1"]},
)
async def create_peer_group(
    request: PeerGroupCreateRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        if request.space_id is not None:
            space_stmt = select(Space).where(Space.id == request.space_id, Space.deleted_at.is_(None))
            space_result = await session.execute(space_stmt)
            space = space_result.scalar_one_or_none()
            if space is None:
                raise HTTPException(status_code=404, detail={"code": "SPACE_NOT_FOUND", "content": "공간을 찾을 수 없습니다."})
            if not _is_space_owner(user_data["user_id"], space):
                raise HTTPException(status_code=403, detail={"code": "PEER_GROUP_FORBIDDEN", "content": "공간등록자만 공간연결 피어그룹을 생성할 수 있습니다."})

        creator_user_id = int(user_data["user_id"])
        group = PeerGroup(
            space_id=request.space_id,
            created_by_user_id=creator_user_id,
            group_name=request.group_name,
            group_type="PEER_REVIEW",
            description=request.description,
            tags=request.tags,
            address=request.address,
            member_ids={"user_ids": [member.user_id for member in request.members]},
            current_member_count=len(request.members),
            status="ACTIVE",
        )
        session.add(group)
        await session.flush()

        rows: list[PeerGroupMember] = []
        creator_in_members = False
        for member in request.members:
            if int(member.user_id) == creator_user_id:
                creator_in_members = True
            row = PeerGroupMember(peer_group_id=group.id, user_id=member.user_id, role=member.role, status="ACTIVE")
            rows.append(row)
            session.add(row)

        if not creator_in_members:
            creator_row = PeerGroupMember(peer_group_id=group.id, user_id=creator_user_id, role="ADMIN", status="ACTIVE")
            rows.append(creator_row)
            session.add(creator_row)

        await session.flush()
        for member in request.members:
            await evaluate_award_and_notify_badges(
                session,
                int(member.user_id),
                trigger=f"peer_group_membership_granted:{group.id}",
            )

        await session.commit()
        await session.refresh(group)
        return _peer_group_to_response(group, rows, int(user_data["user_id"]))
    raise HTTPException(status_code=500, detail={"code": "PEER_GROUP_CREATE_FAILED", "content": "피어그룹 생성 중 오류가 발생했습니다."})


@router.post(
    "",
    response_model=DeliberationResponse,
    status_code=201,
    description=(
        "[화면ID: C18, D10_1, D11][화면명: 제안서 검토 결과 → 피어그룹 선택/요청] 일반 숙의 생성 API.\n"
        "일반숙의(`need_deliberation`)에서만 사용합니다. "
        "`peer_group_ids` 미전달/빈 배열이면 이벤트 공간 제공자가 해당 공간에 생성한 ACTIVE 피어그룹을 자동 매칭합니다.\n"
        "`peer_group_ids`를 직접 전달하면 다른 공간의 그룹도 활성 상태이고 삭제되지 않았으면 요청할 수 있습니다.\n"
        "경량숙의(`light_deliberation_required`)는 이 API를 사용하지 않고 "
        "`GET /api/deliberations/events/{event_id}/light-review/proposal-view` 및 "
        "`PATCH /api/deliberations/{deliberation_id}/light-adjustment`, "
        "`PATCH /api/deliberations/{deliberation_id}/light-review` 흐름을 사용합니다.\n"
        "생성 시 공간 관리자와 피어 멤버에게 알림을 발송하고 피어 의견 임시 row를 자동 생성합니다.\n"
        "피어 의견 요청 대상은 공간 관리자와 선택된 피어그룹의 활성 멤버 중 `ADMIN` 역할을 제외한 사용자입니다. "
        "피어그룹 또는 피어 멤버가 없어도 공간 관리자가 검토 대상이면 일반숙의를 진행할 수 있습니다."
    ),
    openapi_extra={"summary": "숙의 생성", "x-summary-kr": "숙의 생성", "x-screen-ids": ["C18", "D10_1", "D11"]},
)
async def create_deliberation(
    request: DeliberationCreateRequest,
    locale: str | None = Query(None, description="AI 요약/조정 응답 언어. ko 또는 en. query 값이 request body/Accept-Language보다 우선합니다."),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    now = datetime.utcnow()
    response_locale = normalize_locale(locale or request.locale or accept_language)
    async for session in get_async_db():
        stmt = (
            select(Event)
            .where(Event.id == request.event_id, Event.deleted_at.is_(None))
            .options(
                selectinload(Event.space).selectinload(Space.space_rule_sets),
                selectinload(Event.space).selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
                selectinload(Event.deliberation),
            )
        )
        result = await session.execute(stmt)
        event = result.scalar_one_or_none()
        if not event or not event.space:
            raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
        if event.proposer_id != user_data["user_id"]:
            raise HTTPException(status_code=403, detail={"code": "EVENT_FORBIDDEN", "content": "제안자만 숙의를 생성할 수 있습니다."})
        if event.status == "light_deliberation_required":
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "LIGHT_DELIBERATION_REVIEW_REQUIRED",
                    "content": "경량 숙의는 일반 숙의 생성 API를 사용하지 않습니다. 경량 숙의 조정/검토 화면으로 이동해 주세요.",
                    "event_id": event.id,
                    "effective_event_status": event.status,
                    "suggested_endpoint": f"/api/deliberations/events/{event.id}/light-review/proposal-view",
                    "suggested_method": "GET",
                },
            )
        if event.status != "need_deliberation":
            raise HTTPException(status_code=409, detail={"code": "DELIBERATION_NOT_REQUIRED", "content": "현재 이벤트는 숙의 생성이 필요한 상태가 아닙니다."})
        if event.deliberation is not None:
            raise HTTPException(status_code=409, detail={"code": "DELIBERATION_ALREADY_EXISTS", "content": "이미 숙의가 생성되어 있습니다."})

        proposer_stmt = select(User).where(User.id == event.proposer_id, User.deleted_at.is_(None))
        proposer_result = await session.execute(proposer_stmt)
        proposer = proposer_result.scalar_one_or_none()
        if proposer is None:
            raise HTTPException(status_code=404, detail={"code": "PROPOSER_NOT_FOUND", "content": "제안자 정보를 찾을 수 없습니다."})

        owner_user_id = _space_owner_user_id(event.space)
        if owner_user_id is None:
            raise HTTPException(
                status_code=422,
                detail={"code": "SPACE_OWNER_REQUIRED", "content": "일반 숙의는 검토할 공간 관리자 정보가 필요합니다."},
            )

        requested_group_ids = list(dict.fromkeys(request.peer_group_ids))
        if requested_group_ids:
            result = await session.execute(_active_peer_groups().where(PeerGroup.id.in_(requested_group_ids)))
            active_groups = {group.id: group for group in result.scalars()}
            forbidden_ids = [gid for gid in requested_group_ids if gid not in active_groups]
            if forbidden_ids:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "PEER_GROUP_SELECTION_FORBIDDEN",
                        "content": f"활성 상태인 피어그룹만 함께조정을 요청할 수 있습니다: {forbidden_ids}",
                    },
                )
            peer_groups = [active_groups[gid] for gid in requested_group_ids]
        else:
            peer_groups = sorted(await _load_space_owner_peer_groups(session, space=event.space), key=lambda group: group.id)

        group_ids = [group.id for group in peer_groups]
        group_members_map: dict[int, list[int]] = {gid: [] for gid in group_ids}
        group_has_member_rows: set[int] = set()
        if group_ids:
            members_stmt = select(PeerGroupMember).where(
                PeerGroupMember.peer_group_id.in_(group_ids),
                PeerGroupMember.status == "ACTIVE",
                PeerGroupMember.deleted_at.is_(None),
            )
            members_result = await session.execute(members_stmt)
            for member in members_result.scalars().all():
                group_has_member_rows.add(int(member.peer_group_id))
                if _is_peer_review_target(member):
                    group_members_map.setdefault(member.peer_group_id, []).append(member.user_id)

        # N:N 멤버가 비어있는 경우 legacy member_ids도 fallback 사용
        for group in peer_groups:
            if group.id not in group_has_member_rows and not group_members_map.get(group.id):
                group_members_map[group.id] = _extract_peer_member_ids(group.member_ids)

        peer_member_ids = sorted({user_id for user_ids in group_members_map.values() for user_id in user_ids})
        review_user_ids = sorted({owner_user_id, *peer_member_ids})

        risk_result = event.risk_assess_result if isinstance(event.risk_assess_result, dict) else {}
        summary_payload = await _summarize_deliberation(
            event,
            event.space,
            proposer,
            risk_result,
            request.proposal_content,
            locale=response_locale,
        )
        approval_context = _build_deliberation_approval_context(risk_result, event.space)
        event_summary_snapshot = _event_summary_snapshot(event)
        event_summary_snapshot["locale"] = response_locale
        event_summary_snapshot["language"] = response_locale
        deliberation = EventDeliberation(
            event_id=event.id,
            space_id=event.space_id,
            proposer_id=event.proposer_id,
            status="REQUESTED",
            risk_score=risk_result.get("risk_score") if isinstance(risk_result, dict) else None,
            risk_class=risk_result.get("risk_class") if isinstance(risk_result, dict) else None,
            proposal_content=request.proposal_content,
            requester_notes=request.requester_notes,
            summary_title=_normalize_deliberation_title(summary_payload.get("title")) if isinstance(summary_payload, dict) else None,
            summary_payload=summary_payload if isinstance(summary_payload, dict) else None,
            approval_context=approval_context,
            conflict_points=_build_conflict_points(event, risk_result),
            event_summary_snapshot=event_summary_snapshot,
            space_rule_summary=_space_rule_summary(event.space),
            peer_group_snapshot={
                "groups": [
                    {"peer_group_id": group.id, "group_name": group.group_name, "member_count": len(group_members_map.get(group.id, []))}
                    for group in peer_groups
                ],
                "selected_peer_group_ids": group_ids,
                "space_owner_reviewer_user_id": owner_user_id,
                "peer_member_reviewer_user_ids": peer_member_ids,
                "review_target_user_ids": review_user_ids,
            },
            peer_response_target_count=len(review_user_ids),
            peer_response_count=0,
            requested_at=now,
            deadline_at=now + timedelta(hours=request.deadline_hours),
        )
        session.add(deliberation)
        event.status = "deliberation_requested"
        set_event_lifecycle_from_policy_status(event)
        await session.flush()

        for group in peer_groups:
            session.add(EventDeliberationPeerGroup(deliberation_id=deliberation.id, peer_group_id=group.id))

        for peer_user_id in review_user_ids:
            owner_group_id = next((gid for gid, member_ids in group_members_map.items() if peer_user_id in member_ids), None)
            session.add(
                EventDeliberationPeerOpinion(
                    deliberation_id=deliberation.id,
                    peer_group_id=owner_group_id,
                    peer_user_id=peer_user_id,
                    status="DRAFT",
                    draft_payload={},
                )
            )

        proposer_display_name = str(proposer.nickname or proposer.email or "사용자")
        for peer_user_id in review_user_ids:
            await enqueue_push_notification(
                session,
                user_id=peer_user_id,
                notification_type=PushNotificationType.DELIBERATION_REQUESTED,
                category="evidence_package_submission",
                action_code="PEER_SUPPORT_REQUEST",
                title=f"{proposer_display_name}님의 공간 예약 지지 요청",
                body=f"{event.title} 이벤트 지지 여부를 확인해 주세요.",
                target_endpoint=f"/api/deliberations/events/{event.id}",
                target_method="GET",
                target_params={"event_id": event.id},
                payload={"event_id": event.id, "deliberation_id": deliberation.id, "space_id": event.space_id, "kind": "support_request"},
            )

        await session.commit()
        await session.refresh(deliberation)
        return _deliberation_to_response(
            deliberation,
            viewer_user_id=int(user_data["user_id"]),
            locale=response_locale,
        )
    raise HTTPException(status_code=500, detail={"code": "DELIBERATION_CREATE_FAILED", "content": "숙의 생성 중 오류가 발생했습니다."})


@router.get(
    "/light-review-queue",
    response_model=DeliberationLightReviewQueueResponse,
    description="[화면ID: C12-4][화면명: 공간등록자 경량 숙의 검토 대기] 경량숙의 대상 이벤트와 mismatch/warn/fail 카운트를 반환합니다.",
    openapi_extra={"summary": "경량 숙의 검토 대기 목록(공간등록자)", "x-summary-kr": "경량 숙의 검토 대기 목록(공간등록자)", "x-screen-ids": ["C12-4"]},
)
async def list_light_review_queue(
    space_id: int | None = None,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    owner_id = f"u_{user_data['user_id']}"
    async for session in get_async_db():
        pending_event_stmt = (
            select(Event)
            .join(Space, Event.space_id == Space.id)
            .outerjoin(
                EventDeliberation,
                (EventDeliberation.event_id == Event.id) & (EventDeliberation.deleted_at.is_(None)),
            )
            .where(
                Event.deleted_at.is_(None),
                Space.deleted_at.is_(None),
                Space.owner_id == owner_id,
                _light_review_event_filter(),
                EventDeliberation.id.is_(None),
            )
        )
        if space_id is not None:
            pending_event_stmt = pending_event_stmt.where(Event.space_id == space_id)
        pending_event_result = await session.execute(pending_event_stmt)
        for event in pending_event_result.scalars().unique().all():
            await _ensure_light_deliberation_for_event(
                session,
                event_id=event.id,
                viewer_user_id=int(user_data["user_id"]),
            )

        stmt = (
            select(EventDeliberation)
            .join(Event, EventDeliberation.event_id == Event.id)
            .join(Space, Event.space_id == Space.id)
            .where(
                EventDeliberation.deleted_at.is_(None),
                Event.deleted_at.is_(None),
                Space.deleted_at.is_(None),
                Space.owner_id == owner_id,
                _light_review_event_filter(),
            )
            .options(
                selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
            )
            .order_by(EventDeliberation.created_at.desc())
        )
        if space_id is not None:
            stmt = stmt.where(Event.space_id == space_id)

        result = await session.execute(stmt)
        deliberations = list(result.scalars().unique().all())

        items: list[DeliberationLightReviewQueueItem] = []
        for deliberation in deliberations:
            event = deliberation.event
            if not event or not event.space:
                continue
            check_result = event.proposal_check_result if isinstance(event.proposal_check_result, dict) else {}
            items.append(
                DeliberationLightReviewQueueItem(
                    deliberation_id=deliberation.id,
                    event_id=event.id,
                    space_id=event.space_id,
                    event_title=event.title,
                    space_name=event.space.name,
                    event_status=event.status,
                    deliberation_status=deliberation.status,
                    mismatch_count=int(check_result.get("mismatch_count", event.mismatch_count or 0)),
                    warn_count=int(check_result.get("warn_count", 0)),
                    fail_count=int(check_result.get("fail_count", 0)),
                    requested_at=deliberation.requested_at,
                    deadline_at=deliberation.deadline_at,
                )
            )

        return DeliberationLightReviewQueueResponse(items=items, total_count=len(items))
    raise HTTPException(status_code=500, detail={"code": "LIGHT_REVIEW_QUEUE_FETCH_FAILED", "content": "경량 숙의 대기 목록 조회 중 오류가 발생했습니다."})


@router.get(
    "/{deliberation_id}/light-review",
    response_model=DeliberationLightReviewDetailResponse,
    description="[화면ID: C12-4][화면명: 경량 숙의 검토 상세] 체크리스트 결과, 리스크 스코어, 제안자 조정안을 함께 조회합니다.",
    openapi_extra={"summary": "경량 숙의 검토 상세", "x-summary-kr": "경량 숙의 검토 상세", "x-screen-ids": ["C12-4"]},
)
async def get_light_review_detail(
    deliberation_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _light_locale(locale, accept_language)
    async for session in get_async_db():
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(
                selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
            )
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None or deliberation.event.space is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})

        is_proposer = deliberation.proposer_id == user_data["user_id"]
        is_owner = _is_space_owner(user_data["user_id"], deliberation.event.space)
        if not (is_proposer or is_owner):
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "경량 숙의 상세를 조회할 권한이 없습니다."})

        event = deliberation.event
        return DeliberationLightReviewDetailResponse(
            deliberation=_deliberation_to_response(
                deliberation,
                viewer_user_id=int(user_data["user_id"]),
                include_reservation_contact=True,
                locale=response_locale,
            ),
            event_status=event.status,
            proposal_check_status=event.proposal_check_status,
            mismatch_count=event.mismatch_count or 0,
            proposal_check_result=(
                with_policy_check_display_details(event.proposal_check_result, response_locale, adjustment_required=True)
                if isinstance(event.proposal_check_result, dict)
                else None
            ),
            risk_assess_result=event.risk_assess_result if isinstance(event.risk_assess_result, dict) else None,
        )
    raise HTTPException(status_code=500, detail={"code": "LIGHT_REVIEW_FETCH_FAILED", "content": "경량 숙의 상세 조회 중 오류가 발생했습니다."})


@router.get(
    "/events/{event_id}/light-review/proposal-view",
    response_model=LightReviewProposalViewResponse,
    description=(
        "[화면명: 제안서 보기][FE] 경량 숙의 알림 카드 또는 알림함에서 직접 진입할 때 사용하는 화면 전용 API입니다.\n"
        "event_id만으로 현재 규칙(v1.0), 제안 규칙(v1.1), 제안자 코멘트, 남은 시간을 한 번에 반환합니다. "
        "공간 제공자는 can_reject_space_usage=true일 때 최종 거절 버튼을 노출할 수 있습니다. "
        "종료된 간단 조정은 저장된 제안서를 조회 전용으로 반환합니다. "
        "재검토/최종 거절된 경우 rework_reason 또는 rejection_reason을 알림과 동일하게 표시합니다. "
        "재검토를 받은 제안자의 필수 약관 동의가 누락되면 REQUIRED_TERMS_CONSENT_REQUIRED를 반환합니다."
    ),
    openapi_extra={
        "summary": "경량 숙의 제안서 보기(알림 직접 진입)",
        "x-summary-kr": "경량 숙의 제안서 보기(알림 직접 진입)",
        "x-client-scope": "FE",
        "x-screen-ids": ["Trust/제안서 보기"],
    },
)
async def get_light_review_proposal_view_by_event(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _light_locale(locale, accept_language)
    async for session in get_async_db():
        deliberation = await _ensure_light_deliberation_for_event(
            session,
            event_id=event_id,
            viewer_user_id=int(user_data["user_id"]),
            include_closed=True,
        )
        if deliberation is None or deliberation.event is None or deliberation.event.space is None:
            raise HTTPException(status_code=404, detail={"code": "LIGHT_REVIEW_PROPOSAL_NOT_FOUND", "content": "경량 숙의 제안서를 찾을 수 없습니다."})

        event = deliberation.event
        space = event.space
        is_proposer = deliberation.proposer_id == user_data["user_id"]
        is_owner = _is_space_owner(user_data["user_id"], space)
        if not (is_proposer or is_owner):
            raise HTTPException(status_code=403, detail={"code": "LIGHT_REVIEW_PROPOSAL_FORBIDDEN", "content": "제안서 보기 권한이 없습니다."})
        if is_proposer and deliberation.status == "REWORK_REQUIRED":
            state = await consent_status(session, int(user_data["user_id"]))
            if state["required_consent_missing"]:
                raise HTTPException(status_code=403, detail={
                    "code": "REQUIRED_TERMS_CONSENT_REQUIRED",
                    "content": "필수 약관을 확인하고 동의해주세요.",
                    "missing_term_keys": state["missing_term_keys"],
                    "status_endpoint": "/api/terms/me/status",
                })
        image_stmt = (
            select(SpaceImage)
            .where(
                SpaceImage.space_id == space.id,
                SpaceImage.type == "image",
                SpaceImage.deleted_at.is_(None),
            )
            .order_by(SpaceImage.sort.asc(), SpaceImage.id.asc())
        )
        space_images = (await session.execute(image_stmt)).scalars().all()
        space_image_key = next(
            (
                img.key
                for img in space_images
                if isinstance(getattr(img, "key", None), str) and img.key.strip()
            ),
            None,
        )
        review_closed = deliberation.status in LIGHT_REVIEW_CLOSED_STATUSES or not _is_light_review_eligible_event(event)
        deadline = None if review_closed else deliberation.deadline_at
        remaining_seconds, remaining_time_label = _format_light_review_remaining(deadline)
        current_card, proposed_card = _light_adjustment_version_cards(deliberation, space, locale=response_locale)
        approval_context = _approval_context_copy(deliberation)
        light_adjustment = _approval_context_child_copy(approval_context, "light_adjustment")
        owner_review = light_adjustment.get("owner_review") if isinstance(light_adjustment.get("owner_review"), dict) else {}
        space_usage_rejection = approval_context.get("space_usage_rejection") if isinstance(approval_context.get("space_usage_rejection"), dict) else {}
        rework_reason = owner_review.get("review_comment") if owner_review.get("decision") == "rework_required" else None
        rejection_reason = space_usage_rejection.get("reason")

        schedule_bits: list[str] = []
        if event.activity_date is not None:
            schedule_bits.append(str(event.activity_date))
        if event.start_time and event.end_time:
            schedule_bits.append(f"{event.start_time} - {event.end_time}")
        elif event.time_slots:
            schedule_bits.append(", ".join(str(slot) for slot in event.time_slots if slot is not None))

        viewer_state = _light_review_viewer_state(
            deliberation=deliberation,
            space=space,
            viewer_user_id=int(user_data["user_id"]),
        )
        return LightReviewProposalViewResponse(
            reservation_contact=reservation_contact_for_owner(event, space, int(user_data["user_id"])),
            event_card=LightReviewProposalViewEventCard(
                event_id=event.id,
                deliberation_id=deliberation.id,
                event_title=event.title,
                space_name=space.name,
                schedule_label=" ".join(bit for bit in schedule_bits if isinstance(bit, str) and bit.strip()),
                thumbnail_url=_build_public_file_url(space_image_key),
                lifecycle_status=event.lifecycle_status,
            ),
            progress=LightReviewProposalProgress(
                status_label=_localize_light_label("공간 등록자 확인", response_locale),
                status_description=_localize_light_label("완료" if review_closed else "진행중", response_locale),
                remaining_seconds=remaining_seconds,
                remaining_time_label=remaining_time_label,
            ),
            proposal_comment=deliberation.proposal_content,
            rework_reason=str(rework_reason).strip() if rework_reason else None,
            rejection_reason=str(rejection_reason).strip() if rejection_reason else None,
            current_version=current_card,
            proposed_version=proposed_card,
            viewer_role=viewer_state["viewer_role"],
            can_submit_light_adjustment=not review_closed and viewer_state["can_submit_light_adjustment"],
            can_review_light_adjustment=not review_closed and viewer_state["can_review_light_adjustment"],
            can_reject_space_usage=not review_closed and viewer_state["can_reject_space_usage"],
            next_step_for_viewer="NONE" if review_closed else viewer_state["next_step_for_viewer"],
            rule_application_mode="EVENT_EXCEPTION",
        )
    raise HTTPException(status_code=500, detail={"code": "LIGHT_REVIEW_PROPOSAL_FETCH_FAILED", "content": "경량 숙의 제안서 보기 조회 중 오류가 발생했습니다."})


@router.patch(
    "/{deliberation_id}/light-adjustment",
    response_model=DeliberationResponse,
    description="[화면ID: C12-4][화면명: 숙의 제안 및 조정] 제안자가 경량숙의 조정안을 제출/수정합니다. proposed_adjustments를 approval_context에 저장합니다.",
    openapi_extra={"summary": "경량 숙의 조정안 제출(제안자)", "x-summary-kr": "경량 숙의 조정안 제출(제안자)", "x-screen-ids": ["C12-4"]},
)
async def submit_light_adjustment(
    deliberation_id: int,
    request: DeliberationLightAdjustmentSubmitRequest,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    now = datetime.utcnow()
    response_locale = _light_locale(locale, accept_language)
    async for session in get_async_db():
        await policy_lock(session)
        space_loader = selectinload(EventDeliberation.event).selectinload(Event.space)
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(
                space_loader.selectinload(Space.space_rule_sets),
                space_loader.selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
            )
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        event = deliberation.event
        if deliberation.proposer_id != user_data["user_id"]:
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "제안자만 경량 숙의 조정안을 제출할 수 있습니다."})
        if not _is_light_review_eligible_event(event):
            raise HTTPException(status_code=409, detail={"code": "NOT_LIGHT_DELIBERATION", "content": "경량 숙의 대상 이벤트가 아닙니다."})

        if request.proposal_content is not None:
            deliberation.proposal_content = request.proposal_content
        if request.requester_notes is not None:
            deliberation.requester_notes = request.requester_notes

        approval_context = _approval_context_copy(deliberation)
        light_adjustment = _approval_context_child_copy(approval_context, "light_adjustment")
        previous_submission = light_adjustment.get("proposer_submission")
        resubmission_count = int(light_adjustment.get("resubmission_count") or 0)
        if isinstance(previous_submission, dict):
            resubmission_count += 1
        light_adjustment.pop("owner_review", None)
        light_adjustment.pop("applied_policy", None)
        light_adjustment["proposer_submission"] = {
            "submitted_at": now.isoformat(),
            "submitted_by": user_data["user_id"],
            "proposed_adjustments": [item.model_dump() for item in request.proposed_adjustments],
            "proposal_content": deliberation.proposal_content,
            "requester_notes": deliberation.requester_notes,
        }
        light_adjustment["resubmission_count"] = resubmission_count
        approval_context["light_adjustment"] = light_adjustment
        deliberation.approval_context = approval_context
        deliberation.status = "IN_REVIEW"
        event.status = "light_deliberation_required"
        event.lifecycle_status = EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS
        owner_id_raw = (event.space.owner_id or "").strip() if event.space is not None else ""
        if owner_id_raw.startswith("u_") and owner_id_raw.replace("u_", "", 1).isdigit():
            owner_user_id = int(owner_id_raw.replace("u_", "", 1))
            await _close_light_review_required_notifications(
                session,
                event_id=int(event.id),
                owner_user_id=owner_user_id,
                completed_action_code="LIGHT_REVIEW_REQUIRED_SUPERSEDED",
                reason="LIGHT_REVIEW_RESUBMITTED",
            )
            await enqueue_push_notification(
                session,
                user_id=owner_user_id,
                notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
                category="evidence_package_submission",
                action_code="LIGHT_REVIEW_REQUIRED",
                title="간단 조정 검토가 필요합니다",
                body=f"{event.title} 이벤트 조정안이 제출되었습니다.",
                target_endpoint=f"/api/deliberations/events/{event.id}/light-review/proposal-view",
                target_method="GET",
                target_params={"event_id": event.id},
                payload={
                    "event_id": event.id,
                    "deliberation_id": deliberation.id,
                    "space_id": event.space_id,
                    "event_status": event.status,
                    "kind": "light_review_request",
                    "resubmission_count": resubmission_count,
                },
            )

        await session.flush()
        response = _deliberation_to_response(
            deliberation,
            viewer_user_id=int(user_data["user_id"]),
            locale=response_locale,
        )
        await session.commit()
        return response
    raise HTTPException(status_code=500, detail={"code": "LIGHT_ADJUSTMENT_SUBMIT_FAILED", "content": "경량 숙의 조정안 제출 중 오류가 발생했습니다."})


@router.patch(
    "/{deliberation_id}/light-review",
    response_model=DeliberationResponse,
    description="[화면ID: C12-4][화면명: 공간등록자 규칙 제안 검토] 경량숙의 승인/재검토를 결정합니다. approve면 risk_completed, rework_required면 light_deliberation_required로 반영됩니다.",
    openapi_extra={"summary": "경량 숙의 검토 결정(공간등록자)", "x-summary-kr": "경량 숙의 검토 결정(공간등록자)", "x-screen-ids": ["C12-4"]},
)
async def review_light_adjustment(
    deliberation_id: int,
    request: DeliberationLightReviewDecisionRequest,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    now = datetime.utcnow()
    response_locale = _light_locale(locale, accept_language)
    review_comment = (request.review_comment or "").strip()
    session = db
    try:
        await policy_lock(session)
        space_loader = selectinload(EventDeliberation.event).selectinload(Event.space)
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(
                space_loader.selectinload(Space.space_rule_sets),
                space_loader.selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
            )
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None or deliberation.event.space is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})

        event = deliberation.event
        if not _is_space_owner(user_data["user_id"], event.space):
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "공간등록자만 경량 숙의 검토 결정을 할 수 있습니다."})
        if not _is_light_review_eligible_event(event):
            raise HTTPException(status_code=409, detail={"code": "NOT_LIGHT_DELIBERATION", "content": "경량 숙의 대상 이벤트가 아닙니다."})

        approval_context = _approval_context_copy(deliberation)
        light_adjustment = _approval_context_child_copy(approval_context, "light_adjustment")
        if request.decision == "rework_required":
            previous_review = light_adjustment.get("owner_review")
            if deliberation.status == "REWORK_REQUIRED" and isinstance(previous_review, dict) and (
                previous_review.get("decision") == request.decision
                and previous_review.get("reviewed_by") == user_data["user_id"]
                and (previous_review.get("review_comment") or "") == review_comment
            ):
                return _deliberation_to_response(
                    deliberation, viewer_user_id=int(user_data["user_id"]), locale=response_locale,
                )
            if deliberation.status != "IN_REVIEW" or not isinstance(light_adjustment.get("proposer_submission"), dict):
                raise HTTPException(status_code=409, detail={
                    "code": "LIGHT_REVIEW_SUBMISSION_REQUIRED",
                    "content": "제안자가 제출한 조정안이 검토 대기 중일 때 재검토를 요청할 수 있습니다.",
                })
        light_adjustment["owner_review"] = {
            "decision": request.decision,
            "review_comment": review_comment or None,
            "reviewed_at": now.isoformat(),
            "reviewed_by": user_data["user_id"],
        }
        approval_context["light_adjustment"] = light_adjustment
        deliberation.approval_context = approval_context

        if request.decision == "approve":
            deliberation.status = "COMPLETED"
            deliberation.completed_at = now
            light_adjustment["applied_policy"] = {
                "mode": "EVENT_EXCEPTION",
                "space_rule_changed": False,
                "applied_at": now.isoformat(),
                "approved_adjustments": (
                    light_adjustment.get("proposer_submission", {}).get("proposed_adjustments")
                    if isinstance(light_adjustment.get("proposer_submission"), dict)
                    else []
                ),
                "message": "승인된 경량 조정안은 현재 이벤트에 한정된 예외로 저장되며, 공간 기본 규칙은 변경하지 않습니다.",
            }
            approval_context["light_adjustment"] = light_adjustment
            deliberation.approval_context = approval_context
            _approve_schedule_exception_for_event(
                event,
                deliberation_id=int(deliberation.id),
                approval_type="LIGHT_DELIBERATION",
                approved_at=now,
            )
            event.status = "risk_completed"
            set_event_lifecycle_from_policy_status(event)
            record_approved_conditions(event, deliberation)
            await enqueue_local_rule_change_proposal_notification(session, deliberation=deliberation, space=event.space)
            proposer = await session.get(User, event.proposer_id)
            if proposer is None:
                raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "content": "이벤트 제안자를 찾을 수 없습니다."})
            existing_payment = await get_payment_by_event(session, event.id, proposer.id)
            if existing_payment is None:
                await create_event_payment(session, event, proposer)
            notification_title = "간단 조정이 승인되었습니다"
            notification_body = f"{event.title} 이벤트가 승인되어 다음 단계로 진행할 수 있습니다."
            notification_action_code = "LIGHT_REVIEW_APPROVED"
            notification_target_endpoint = f"/api/payments/events/{event.id}"
            notification_target_params = {"event_id": event.id}
            notification_payload_kind = "light_review_approved_payment"
        else:
            deliberation.status = "REWORK_REQUIRED"
            # The event trigger verifies the recorded provider decision before permitting the transition.
            await session.flush([deliberation])
            event.status = "light_deliberation_required"
            set_event_lifecycle_from_policy_status(event)
            notification_title = "규칙 수정 제안 요청"
            notification_body = f"{event.title} 이벤트 조정안을 다시 제출해 주세요."
            if review_comment:
                notification_body = f"{notification_body}\n보완 사유: {review_comment}"
            notification_action_code = "LIGHT_REVIEW_REWORK_REQUIRED"
            notification_target_endpoint = f"/api/deliberations/events/{event.id}/light-review/proposal-view"
            notification_target_params = {"event_id": event.id}
            notification_payload_kind = "light_review_rework_required"

        await _close_light_review_required_notifications(
            session,
            event_id=int(event.id),
            owner_user_id=int(user_data["user_id"]),
            completed_action_code=notification_action_code,
            reason="LIGHT_REVIEW_DECIDED",
        )

        await enqueue_push_notification(
            session,
            user_id=event.proposer_id,
            notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
            category="issue_rule_adjustment",
            action_code=notification_action_code,
            title=notification_title,
            body=notification_body,
            target_endpoint=notification_target_endpoint,
            target_method="GET",
            target_params=notification_target_params,
            payload={
                "event_id": event.id,
                "deliberation_id": deliberation.id,
                "event_status": event.status,
                "kind": notification_payload_kind,
                "rework_reason": review_comment or None,
            },
        )

        await session.flush()
        await evaluate_award_and_notify_badges(
            session,
            int(user_data["user_id"]),
            trigger=f"light_review_decision:{deliberation.id}",
        )
        response = _deliberation_to_response(
            deliberation,
            viewer_user_id=int(user_data["user_id"]),
            locale=response_locale,
        )
        await session.commit()
    except DBAPIError as exc:
        original = exc.orig
        cause = getattr(original, "__cause__", None)
        if getattr(original, "sqlstate", None) != "42501" or getattr(cause, "message", None) != "REQUIRED_TERMS_CONSENT_REQUIRED":
            raise
        await session.rollback()
        raise HTTPException(status_code=403, detail={
            "code": "PROPOSER_TERMS_CONSENT_REQUIRED",
            "content": (
                "The event proposer must confirm the required terms before you can submit your decision."
                if response_locale == "en" else "모임 제안자가 필수 약관 확인을 완료한 후 다시 제출해 주세요."
            ),
        }) from None
    return response


@router.post(
    "/{deliberation_id}/reject",
    response_model=DeliberationResponse,
    description=(
        "[간단조정 최종 거절/함께조정 초기 거절] 함께조정은 REQUESTED/IN_REVIEW의 공간제공자만 초기 거절 가능하며, 최종 결정·조건 동의 대기는 제외합니다. "
        "거절 사유는 필수이며, 이벤트는 `status=rejected`, `lifecycle_status=REJECTED`로 종료됩니다. "
        "기존 공간 점유는 해제되고 제안자·신청 참여자·배정 피어에게 결과를 알립니다. 기존 요청 알림은 완료 처리하며 결과 조회로 연결합니다. 초기 거절은 rejection_stage=INITIAL로 기록합니다."
    ),
    openapi_extra={
        "summary": "공간 사용 최종 거절",
        "x-summary-kr": "공간 사용 최종 거절",
        "x-screen-ids": ["C12-4", "D5", "D7-1"],
    },
)
async def reject_space_usage(
    deliberation_id: int,
    request: DeliberationSpaceUsageRejectRequest,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    rejection_reason = request.reject_reason.strip()
    if not rejection_reason:
        raise HTTPException(status_code=422, detail={"code": "REJECTION_REASON_REQUIRED", "content": "공간 사용 거절 사유를 입력해 주세요."})

    response_locale = _light_locale(locale, accept_language)
    now = datetime.utcnow()
    async for session in get_async_db():
        await policy_lock(session)
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .with_for_update(of=EventDeliberation).execution_options(populate_existing=True)
            .options(
                selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
                selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
            )
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None or deliberation.event.space is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})

        event = deliberation.event
        space = event.space
        owner_user_id = int(user_data["user_id"])
        if not _is_space_owner(owner_user_id, space):
            raise HTTPException(status_code=403, detail={"code": "SPACE_USAGE_REJECTION_FORBIDDEN", "content": "공간 제공자만 공간 사용을 거절할 수 있습니다."})
        if not _can_space_owner_reject_usage(
            deliberation=deliberation,
            event=event,
            space=space,
            user_id=owner_user_id,
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "SPACE_USAGE_REJECTION_NOT_AVAILABLE",
                    "content": "결제 전 진행 중인 숙의에서만 공간 사용을 거절할 수 있습니다.",
                    "event_status": event.status,
                    "lifecycle_status": event.lifecycle_status,
                    "deliberation_status": deliberation.status,
                },
            )

        initial = (event.proposal_check_status or "").upper() == "GENERAL_DELIBERATION"
        previous_status = deliberation.status
        approval_context = _approval_context_copy(deliberation)
        approval_context["space_usage_rejection"] = {
            "reason": rejection_reason,
            "rejected_at": now.isoformat(),
            "rejected_by": owner_user_id,
            "source": "SPACE_OWNER_INITIAL_DECISION" if initial else "SPACE_OWNER_FINAL_DECISION",
            "stage": "INITIAL" if initial else "FINAL",
            "label": "초기 거절" if initial else "최종 거절",
            "previous_status": previous_status,
        }
        if initial:
            approval_context["final_result"] = {
                "outcome": "REJECTED", "rejection_stage": "INITIAL", "reason": rejection_reason,
                "finalized_at": now.isoformat(),
            }
        deliberation.approval_context = approval_context
        deliberation.status = "REJECTED"
        deliberation.completed_at = now
        event.status = "rejected"
        event.lifecycle_status = EVENT_LIFECYCLE_REJECTED

        participant_stmt = select(EventParticipant).where(
            EventParticipant.event_id == event.id,
            EventParticipant.deleted_at.is_(None),
        )
        participant_result = await session.execute(participant_stmt)
        recipient_ids: set[int] = {int(event.proposer_id)}
        rejected_participant_count = 0
        for participant in participant_result.scalars().all():
            if participant.application_status in {"CANCELLED", "REJECTED"}:
                continue
            participant.application_status = "REJECTED"
            recipient_ids.add(int(participant.user_id))
            rejected_participant_count += 1

        await release_event_occupancy(session, int(event.id))
        await _close_light_review_required_notifications(
            session,
            event_id=int(event.id),
            owner_user_id=owner_user_id,
            completed_action_code="EVENT_SPACE_USAGE_REJECTED",
            reason="SPACE_USAGE_REJECTED",
        )

        if initial:
            peer_ids = set((await session.execute(select(EventDeliberationPeerOpinion.peer_user_id).where(
                EventDeliberationPeerOpinion.deliberation_id == deliberation.id,
                EventDeliberationPeerOpinion.deleted_at.is_(None),
            ))).scalars().all())
            peer_ids.discard(owner_user_id)
            recipient_ids.update(int(peer_id) for peer_id in peer_ids)
            await _close_general_rejection_requests(session, deliberation=deliberation)
            await audit(session, None, "GENERAL_DELIBERATION_INITIAL_REJECTED", user_id=owner_user_id,
                reason=rejection_reason, details={"event_id": event.id, "deliberation_id": deliberation.id,
                "previous_status": previous_status, "rejection_stage": "INITIAL"})

        for recipient_id in sorted(recipient_ids):
            rejection_body_ko = f"{event.title}의 공간 사용이 거절되었습니다.\n거절 사유: {rejection_reason}"
            rejection_body_en = f"Space use for {event.title} was declined.\nReason: {rejection_reason}"
            await enqueue_push_notification(
                session,
                user_id=recipient_id,
                notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
                category="normal",
                action_code="EVENT_SPACE_USAGE_REJECTED",
                title="공간 사용이 거절되었습니다",
                body=rejection_body_ko,
                title_i18n={"ko": "공간 사용이 거절되었습니다", "en": "Space use was declined"},
                body_i18n={
                    "ko": rejection_body_ko,
                    "en": rejection_body_en,
                },
                target_endpoint=f"/api/deliberations/{deliberation.id}/peer-proposal-summary" if initial and (recipient_id in peer_ids or recipient_id == int(event.proposer_id)) else f"/api/events/{event.id}",
                target_method="GET",
                target_params={"event_id": event.id, "deliberation_id": deliberation.id} if initial else {"event_id": event.id},
                payload={
                    "event_id": event.id,
                    "deliberation_id": deliberation.id,
                    "event_status": event.status,
                    "lifecycle_status": EVENT_LIFECYCLE_REJECTED,
                    "rejection_reason": rejection_reason,
                    "rejection_stage": "INITIAL" if initial else "FINAL",
                    "view_mode": "result",
                    "rejected_participant_count": rejected_participant_count,
                },
            )

        await session.commit()
        await session.refresh(deliberation)
        return _deliberation_to_response(
            deliberation,
            viewer_user_id=owner_user_id,
            locale=response_locale,
        )
    raise HTTPException(status_code=500, detail={"code": "SPACE_USAGE_REJECTION_FAILED", "content": "공간 사용 거절 처리 중 오류가 발생했습니다."})


@router.get(
    "/{deliberation_id}/evidence-request",
    response_model=DeliberationEvidenceRequestResponse,
    description=(
        "[Trust][화면명: 추가 증빙 제출] 추가 증빙 요청 화면 진입 시 사용하는 API입니다.\n"
        "증빙 요청 안내, 요청 주체, 마감 시각, 내 기존 제출 내역을 함께 반환합니다."
    ),
    openapi_extra={
        "summary": "추가 증빙 요청 상세 조회",
        "x-summary-kr": "추가 증빙 요청 상세 조회",
        "x-client-scope": "FE",
        "x-screen-ids": ["Trust/추가 증빙 제출", "Trust/추가 증빙 제출 완료"],
    },
)
async def get_deliberation_evidence_request(
    deliberation_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        if deliberation.proposer_id != user_data["user_id"]:
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "제안자만 추가 증빙 요청을 조회할 수 있습니다."})

        submission_stmt = select(EventDeliberationEvidenceSubmission).where(
            EventDeliberationEvidenceSubmission.deliberation_id == deliberation_id,
            EventDeliberationEvidenceSubmission.submitter_user_id == user_data["user_id"],
            EventDeliberationEvidenceSubmission.deleted_at.is_(None),
        )
        submission_result = await session.execute(submission_stmt)
        submission = submission_result.scalar_one_or_none()

        peer_snapshot = deliberation.peer_group_snapshot if isinstance(deliberation.peer_group_snapshot, dict) else {}
        group_rows = peer_snapshot.get("groups") if isinstance(peer_snapshot.get("groups"), list) else []
        peer_group_names = [
            str(group_row.get("group_name"))
            for group_row in group_rows
            if isinstance(group_row, dict) and isinstance(group_row.get("group_name"), str)
        ]
        requested_by_label = peer_group_names[0] if peer_group_names else "피어그룹"
        request_description = deliberation.requester_notes or deliberation.proposal_content

        return DeliberationEvidenceRequestResponse(
            deliberation_id=deliberation.id,
            event_id=deliberation.event_id,
            event_title=deliberation.event.title,
            deliberation_status=deliberation.status,
            request_title="추가 증빙 요청",
            request_description=request_description,
            requested_by_label=requested_by_label,
            peer_group_names=peer_group_names,
            requested_at=deliberation.requested_at,
            deadline_at=deliberation.deadline_at,
            min_image_count=1,
            max_image_count=3,
            can_submit=True,
            my_submission=_evidence_submission_to_response(submission) if submission else None,
        )
    raise HTTPException(status_code=500, detail={"code": "EVIDENCE_REQUEST_FETCH_FAILED", "content": "추가 증빙 요청 조회 중 오류가 발생했습니다."})


@router.put(
    "/{deliberation_id}/evidence-submissions/me",
    response_model=DeliberationEvidenceSubmissionResponse,
    description=(
        "[Trust][화면명: 추가 증빙 제출] 제안자가 추가 증빙 패키지를 제출합니다.\n"
        "이미지 key 목록과 설명을 저장하며, 제출 완료 후 피어 검토용 알림을 발송합니다."
    ),
    openapi_extra={
        "summary": "추가 증빙 패키지 제출",
        "x-summary-kr": "추가 증빙 패키지 제출",
        "x-client-scope": "FE",
        "x-screen-ids": ["Trust/추가 증빙 제출"],
    },
)
async def upsert_deliberation_evidence_submission(
    deliberation_id: int,
    request: DeliberationEvidenceSubmissionUpsertRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    now = datetime.utcnow()
    async for session in get_async_db():
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        if deliberation.proposer_id != user_data["user_id"]:
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "제안자만 추가 증빙을 제출할 수 있습니다."})

        submission_stmt = select(EventDeliberationEvidenceSubmission).where(
            EventDeliberationEvidenceSubmission.deliberation_id == deliberation_id,
            EventDeliberationEvidenceSubmission.submitter_user_id == user_data["user_id"],
            EventDeliberationEvidenceSubmission.deleted_at.is_(None),
        )
        submission_result = await session.execute(submission_stmt)
        submission = submission_result.scalar_one_or_none()
        if submission is None:
            submission = EventDeliberationEvidenceSubmission(
                deliberation_id=deliberation_id,
                submitter_user_id=user_data["user_id"],
                requested_at=deliberation.requested_at,
            )
            session.add(submission)

        submission.status = "SUBMITTED"
        submission.image_keys = request.image_keys
        submission.action_note = request.action_note
        submission.submitted_at = now

        peer_stmt = select(EventDeliberationPeerOpinion.peer_user_id).where(
            EventDeliberationPeerOpinion.deliberation_id == deliberation.id,
            EventDeliberationPeerOpinion.deleted_at.is_(None),
        )
        peer_result = await session.execute(peer_stmt)
        peer_user_ids = sorted({int(row[0]) for row in peer_result.all()})
        if peer_user_ids:
            existing_notification_stmt = select(PushNotification).where(
                PushNotification.deleted_at.is_(None),
                PushNotification.user_id.in_(peer_user_ids),
                PushNotification.payload["deliberation_id"].astext == str(deliberation.id),
                PushNotification.payload["action_code"].astext == "PEER_EVIDENCE_PACKAGE_SUBMITTED",
                _active_action_notification_filter(),
            )
            existing_notification_result = await session.execute(existing_notification_stmt)
            for notification in existing_notification_result.scalars().all():
                _mark_notification_action_completed(
                    notification,
                    completed_at=now,
                    completed_action_code="PEER_EVIDENCE_PACKAGE_RESUBMITTED",
                    reason="EVIDENCE_PACKAGE_RESUBMITTED",
                )
        for peer_user_id in peer_user_ids:
            await enqueue_push_notification(
                session,
                user_id=peer_user_id,
                notification_type=PushNotificationType.DELIBERATION_REQUESTED,
                category="evidence_package_submission",
                action_code="PEER_EVIDENCE_PACKAGE_SUBMITTED",
                title="피어 확인 (재)요청됨",
                body=f"{deliberation.event.title} 추가 자료가 제출되었습니다. 다시 확인해 주세요.",
                target_endpoint=f"/api/deliberations/{deliberation.id}/peer-evidence-review",
                target_method="GET",
                target_params={"deliberation_id": deliberation.id},
                payload={
                    "deliberation_id": deliberation.id,
                    "event_id": deliberation.event_id,
                    "kind": "evidence_submission",
                    "submitted_by": user_data["user_id"],
                },
            )

        await session.commit()
        await session.refresh(submission)
        return _evidence_submission_to_response(submission)
    raise HTTPException(status_code=500, detail={"code": "EVIDENCE_SUBMISSION_FAILED", "content": "추가 증빙 제출 중 오류가 발생했습니다."})


@router.get(
    "/{deliberation_id}/peer-evidence-review",
    response_model=PeerEvidenceReviewDetailResponse,
    description=(
        "[Trust][화면명: 피어 확인/리뷰] 공간 관리자/피어 검토자가 제출된 증빙 패키지와 참여자 신호를 함께 확인하는 리뷰 화면 API입니다.\n"
        "Host Proof, Participant Signals, 내 기존 리뷰 결과를 함께 반환합니다."
    ),
    openapi_extra={
        "summary": "피어 증빙 패키지 리뷰 상세 조회",
        "x-summary-kr": "피어 증빙 패키지 리뷰 상세 조회",
        "x-client-scope": "FE",
        "x-screen-ids": ["Trust/피어확인", "Trust/확인-리뷰"],
    },
)
async def get_peer_evidence_review(
    deliberation_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        deliberation_stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        deliberation = (await session.execute(deliberation_stmt)).scalar_one_or_none()
        if deliberation is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})

        opinion = await _get_my_peer_opinion(session, deliberation_id, int(user_data["user_id"]))
        if opinion is None:
            raise HTTPException(status_code=403, detail={"code": "PEER_EVIDENCE_REVIEW_FORBIDDEN", "content": "피어 확인 대상 사용자만 증빙 패키지를 검토할 수 있습니다."})

        return await _build_peer_evidence_review_detail(session, deliberation=deliberation, peer_opinion=opinion)
    raise HTTPException(status_code=500, detail={"code": "PEER_EVIDENCE_REVIEW_FETCH_FAILED", "content": "피어 증빙 패키지 리뷰 조회 중 오류가 발생했습니다."})


async def _has_pending_proposer_evidence_review_result_notification(
    session: AsyncSession,
    *,
    deliberation_id: int,
    proposer_id: int,
) -> bool:
    result = await session.execute(
        select(PushNotification.payload).where(
            PushNotification.user_id == proposer_id,
            PushNotification.deleted_at.is_(None),
            PushNotification.category == "evidence_package_submission",
            PushNotification.target_endpoint == f"/api/deliberations/{deliberation_id}/evidence-request",
            PushNotification.payload["action_code"].astext == "PROPOSER_EVIDENCE_REVIEW_RESULT",
        )
    )
    for payload in result.scalars().all():
        if not isinstance(payload, dict):
            continue
        if payload.get("decision") in {"PARTIAL_COMPLEMENT_REQUIRED", "ADDITIONAL_REVIEW_REQUIRED"}:
            return True
    return False


@router.post(
    "/{deliberation_id}/peer-evidence-review/me",
    response_model=PeerEvidenceReviewDecisionResponse,
    description=(
        "[Trust][화면명: 피어 확인/리뷰 결과 제출] 공간 관리자/피어 검토자가 증빙 패키지 검토 결과를 제출합니다.\n"
        "decision=CONFIRMED 이면 사실과 일치함, PARTIAL_COMPLEMENT_REQUIRED 이면 일부 보완 필요, "
        "ADDITIONAL_REVIEW_REQUIRED 이면 추가 확인 필요로 처리합니다."
    ),
    openapi_extra={
        "summary": "피어 증빙 패키지 리뷰 결과 제출",
        "x-summary-kr": "피어 증빙 패키지 리뷰 결과 제출",
        "x-client-scope": "FE",
        "x-screen-ids": ["Trust/확인-리뷰", "Trust/보완 필요 입력", "Trust/추가 확인 필요 입력"],
    },
)
async def submit_peer_evidence_review(
    deliberation_id: int,
    request: PeerEvidenceReviewSubmitRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    now = datetime.utcnow()
    async for session in get_async_db():
        deliberation_stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .with_for_update(of=EventDeliberation).execution_options(populate_existing=True)
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        deliberation = (await session.execute(deliberation_stmt)).scalar_one_or_none()
        if deliberation is None or deliberation.event is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})

        opinion = await _get_my_peer_opinion(session, deliberation_id, int(user_data["user_id"]))
        if opinion is None:
            raise HTTPException(status_code=403, detail={"code": "PEER_EVIDENCE_REVIEW_FORBIDDEN", "content": "피어 확인 대상 사용자만 증빙 패키지 리뷰 결과를 제출할 수 있습니다."})

        if deliberation.status in {"REJECTED", "CANCELLED"}:
            _assert_peer_opinion_open(deliberation)

        if request.decision != "CONFIRMED" and not (request.comment or "").strip():
            raise HTTPException(status_code=400, detail={"code": "PEER_EVIDENCE_REVIEW_COMMENT_REQUIRED", "content": "보완 필요 또는 추가 확인 필요 시 설명을 입력해야 합니다."})

        review_payload = {
            "decision": request.decision,
            "comment": (request.comment or "").strip() or None,
            "reason_tags": request.reason_tags,
            "submitted_at": now.isoformat(),
        }

        draft_payload = opinion.draft_payload if isinstance(opinion.draft_payload, dict) else {}
        submitted_payload = opinion.submitted_payload if isinstance(opinion.submitted_payload, dict) else {}
        draft_payload["evidence_review"] = review_payload
        submitted_payload["evidence_review"] = review_payload
        opinion.draft_payload = draft_payload
        opinion.submitted_payload = submitted_payload
        opinion.status = "SUBMITTED"
        opinion.submitted_at = now

        decision_label = {
            "CONFIRMED": "사실과 일치함",
            "PARTIAL_COMPLEMENT_REQUIRED": "일부 보완 필요",
            "ADDITIONAL_REVIEW_REQUIRED": "추가 확인 필요",
        }[request.decision]
        if request.decision == "CONFIRMED":
            proposer_notification_title = "피어 확인 완료"
            proposer_notification_body = f"{deliberation.event.title} 증빙 패키지가 신뢰 기록으로 확인되었습니다."
            proposer_target_endpoint = "/api/trust/receipts"
            proposer_target_params = {"event_id": deliberation.event_id}
        else:
            proposer_notification_title = "추가 증빙 요청 (피어 요청)"
            proposer_notification_body = f"{deliberation.event.title} 증빙 패키지에 대한 피어 검토 결과: {decision_label}"
            proposer_target_endpoint = f"/api/deliberations/{deliberation.id}/evidence-request"
            proposer_target_params = {"deliberation_id": deliberation.id}

        should_enqueue_proposer_notification = True
        if request.decision != "CONFIRMED":
            should_enqueue_proposer_notification = not await _has_pending_proposer_evidence_review_result_notification(
                session,
                deliberation_id=deliberation.id,
                proposer_id=deliberation.proposer_id,
            )
        if should_enqueue_proposer_notification:
            await enqueue_push_notification(
                session,
                user_id=deliberation.proposer_id,
                notification_type=PushNotificationType.DELIBERATION_REQUESTED,
                category="evidence_package_submission",
                action_code="PROPOSER_EVIDENCE_REVIEW_RESULT",
                title=proposer_notification_title,
                body=proposer_notification_body,
                target_endpoint=proposer_target_endpoint,
                target_method="GET",
                target_params=proposer_target_params,
                payload={
                    "deliberation_id": deliberation.id,
                    "event_id": deliberation.event_id,
                    "decision": request.decision,
                    "reviewed_by": int(user_data["user_id"]),
                },
            )

        await session.flush()
        progress_meta = await _sync_peer_opinions_progress_to_api_and_d(
            session,
            deliberation=deliberation,
        )
        ready, finalize_meta = await _finalize_peer_summaries_if_ready(
            session,
            deliberation=deliberation,
            trigger_user_id=int(user_data["user_id"]),
        )
        logger.info(
            "Peer evidence review submitted: deliberation_id=%s peer_user_id=%s submitted=%s/%s ready=%s",
            deliberation_id,
            user_data["user_id"],
            progress_meta.get("submitted_count"),
            progress_meta.get("total_required"),
            ready,
        )
        if ready:
            logger.info(
                "Peer evidence review finalize triggered: deliberation_id=%s ecs_status=%s",
                deliberation_id,
                finalize_meta.get("ecs_status_code"),
            )
        await evaluate_award_and_notify_badges(
            session,
            int(user_data["user_id"]),
            trigger=f"peer_evidence_review_submitted:{deliberation_id}",
        )
        await session.commit()
        return PeerEvidenceReviewDecisionResponse(
            decision=request.decision,
            comment=review_payload["comment"],
            reason_tags=request.reason_tags,
            submitted_at=now,
        )
    raise HTTPException(status_code=500, detail={"code": "PEER_EVIDENCE_REVIEW_SUBMIT_FAILED", "content": "피어 증빙 패키지 리뷰 결과 제출 중 오류가 발생했습니다."})


@router.get(
    "/{deliberation_id}/peer-proposal-summary",
    response_model=PeerDeliberationSummaryResponse,
    description="[화면ID: D2][화면명: 숙의제안서 요약(검토자)] 공간 관리자/피어 검토자가 일반숙의 제안서 요약을 읽는 화면 API. 체크리스트/리스크/내 임시저장 의견을 함께 반환합니다.",
    openapi_extra={"summary": "일반숙의 제안서 요약 조회(피어)", "x-summary-kr": "일반숙의 제안서 요약 조회(피어)", "x-screen-ids": ["D2"]},
)
async def get_peer_proposal_summary(
    deliberation_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _light_locale(locale, accept_language)
    async for session in get_async_db():
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(
                selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
                selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
            )
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})

        my_opinion = await _get_my_peer_opinion(session, deliberation_id, user_data["user_id"])
        if my_opinion is None and deliberation.proposer_id != user_data["user_id"] and not _is_space_owner(user_data["user_id"], deliberation.event.space):
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "일반숙의 요약을 조회할 권한이 없습니다."})

        event = deliberation.event
        return PeerDeliberationSummaryResponse(
            review_closed=deliberation.status not in {"REQUESTED", "IN_REVIEW"},
            review_status_label=(
                ("Closed adjustment" if response_locale == "en" else "종료된 조정")
                if deliberation.status in {"REJECTED", "CANCELLED", "COMPLETED"}
                else ("Opinion collection closed" if response_locale == "en" else "의견 수집 종료")
            ) if deliberation.status not in {"REQUESTED", "IN_REVIEW"} else None,
            can_submit_peer_opinion=my_opinion is not None and deliberation.status in {"REQUESTED", "IN_REVIEW"},
            deliberation=_deliberation_to_response(
                deliberation,
                viewer_user_id=int(user_data["user_id"]),
                include_reservation_contact=True,
                locale=response_locale,
            ),
            event_status=event.status,
            proposal_check_result=(
                with_policy_check_display_details(event.proposal_check_result, response_locale, adjustment_required=True)
                if isinstance(event.proposal_check_result, dict)
                else None
            ),
            risk_assess_result=event.risk_assess_result if isinstance(event.risk_assess_result, dict) else None,
            my_opinion=_opinion_to_response(my_opinion) if my_opinion else None,
        )
    raise HTTPException(status_code=500, detail={"code": "PEER_PROPOSAL_SUMMARY_FETCH_FAILED", "content": "일반숙의 제안서 요약 조회 중 오류가 발생했습니다."})


@router.put(
    "/{deliberation_id}/peer-opinions/me/draft",
    response_model=PeerOpinionResponse,
    description="[화면ID: D4][화면명: 참여자 의견 취합 임시저장] 공간 관리자/피어 검토자의 의견 작성 단계 임시저장 API. FE 스텝 이동(이전/다음) 중간 상태를 저장합니다.",
    openapi_extra={"summary": "피어 의견 임시저장", "x-summary-kr": "피어 의견 임시저장", "x-screen-ids": ["D4"]},
)
async def save_peer_opinion_draft(
    deliberation_id: int,
    request: PeerOpinionDraftRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        deliberation = await _lock_peer_deliberation(session, deliberation_id)
        opinion = await _get_my_peer_opinion(session, deliberation_id, user_data["user_id"])
        if opinion is None:
            raise HTTPException(status_code=403, detail={"code": "PEER_OPINION_FORBIDDEN", "content": "피어 의견 임시저장 권한이 없습니다."})
        _assert_peer_opinion_open(deliberation)
        if opinion.status == "SUBMITTED":
            raise HTTPException(status_code=409, detail={"code": "PEER_OPINION_ALREADY_SUBMITTED", "content": "이미 제출된 의견은 임시저장할 수 없습니다."})

        opinion.draft_payload = request.model_dump()
        opinion.status = "DRAFT"
        await session.commit()
        await session.refresh(opinion)
        return _opinion_to_response(opinion)
    raise HTTPException(status_code=500, detail={"code": "PEER_OPINION_DRAFT_SAVE_FAILED", "content": "피어 의견 임시저장 중 오류가 발생했습니다."})


@router.post(
    "/{deliberation_id}/peer-opinions/me/submit",
    response_model=PeerOpinionResponse,
    description=(
        "[화면ID: D4, D3][화면명: 참여자 의견 취합 제출] 공간 관리자/피어 검토자 의견 최종 제출 API. "
        "제출 후 상태를 SUBMITTED로 변경하고 즉시 응답합니다. "
        "SLM ECS 요약/제안자 A-B 옵션 생성은 응답 이후 백그라운드에서 처리됩니다."
    ),
    openapi_extra={"summary": "피어 의견 제출", "x-summary-kr": "피어 의견 제출", "x-screen-ids": ["D4", "D3"]},
)
async def submit_peer_opinion(
    deliberation_id: int,
    request: PeerOpinionSubmitRequest,
    background_tasks: BackgroundTasks,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    now = datetime.utcnow()
    async for session in get_async_db():
        deliberation = await _lock_peer_deliberation(session, deliberation_id)
        opinion = await _get_my_peer_opinion(session, deliberation_id, user_data["user_id"])
        if opinion is None:
            raise HTTPException(status_code=403, detail={"code": "PEER_OPINION_FORBIDDEN", "content": "피어 의견 제출 권한이 없습니다."})
        _assert_peer_opinion_open(deliberation)
        opinion.submitted_payload = request.model_dump()
        opinion.draft_payload = request.model_dump()
        opinion.status = "SUBMITTED"
        opinion.submitted_at = now
        await session.commit()
        await session.refresh(opinion)
        background_tasks.add_task(
            _run_peer_opinion_post_submit_work,
            deliberation_id,
            int(user_data["user_id"]),
        )
        logger.info(
            "Peer opinion submitted and queued for post-submit sync: deliberation_id=%s peer_user_id=%s",
            deliberation_id,
            user_data["user_id"],
        )
        return _opinion_to_response(opinion)
    raise HTTPException(status_code=500, detail={"code": "PEER_OPINION_SUBMIT_FAILED", "content": "피어 의견 제출 중 오류가 발생했습니다."})


@router.get(
    "/{deliberation_id}/peer-opinions",
    response_model=PeerOpinionListResponse,
    description="[화면ID: D3][화면명: ECS 의견 수집/목록] 일반숙의 검토자 의견 목록 조회 API. 공간 관리자/피어 제출 여부와 작성 내용을 검토할 때 사용합니다.",
    openapi_extra={"summary": "피어 의견 목록 조회", "x-summary-kr": "피어 의견 목록 조회", "x-screen-ids": ["D3"]},
)
async def list_peer_opinions(
    deliberation_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        deliberation_stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        deliberation_result = await session.execute(deliberation_stmt)
        deliberation = deliberation_result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None or deliberation.event.space is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        if not (deliberation.proposer_id == user_data["user_id"] or _is_space_owner(user_data["user_id"], deliberation.event.space)):
            raise HTTPException(status_code=403, detail={"code": "PEER_OPINION_FORBIDDEN", "content": "피어 의견 목록을 조회할 권한이 없습니다."})

        stmt = select(EventDeliberationPeerOpinion).where(
            EventDeliberationPeerOpinion.deliberation_id == deliberation_id,
            EventDeliberationPeerOpinion.deleted_at.is_(None),
        )
        result = await session.execute(stmt)
        opinions = list(result.scalars().all())
        items = [_opinion_to_response(opinion) for opinion in opinions]
        return PeerOpinionListResponse(items=items, total_count=len(items))
    raise HTTPException(status_code=500, detail={"code": "PEER_OPINION_LIST_FETCH_FAILED", "content": "피어 의견 목록 조회 중 오류가 발생했습니다."})


@router.post(
    "/{deliberation_id}/peer-opinions/aggregate-summary",
    response_model=GeneralDeliberationAggregateResponse,
    description=(
        "[화면ID: D3][화면명: 피어 의견 취합 완료][BE_INTERNAL] 피어 의견 종합 요약 생성 API.\n"
        "모든 의견 제출 완료 또는 마감시간 도달 시 SLM ecs/summarize를 호출하고 결과를 DB에 저장합니다.\n"
        "일반적으로 FE가 직접 호출하지 않고, 피어 의견 제출 완료 트리거에서 백엔드가 자동 실행합니다.\n"
        "운영/재처리 목적의 수동 호출만 허용합니다."
    ),
    openapi_extra={
        "summary": "피어 의견 종합 요약 생성(내부 트리거)",
        "x-summary-kr": "피어 의견 종합 요약 생성(내부 트리거)",
        "x-client-scope": "BE_INTERNAL",
        "x-screen-ids": ["D3"],
    },
)
async def aggregate_peer_opinions_summary(
    deliberation_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        deliberation_stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        deliberation_result = await session.execute(deliberation_stmt)
        deliberation = deliberation_result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None or deliberation.event.space is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        if not (deliberation.proposer_id == user_data["user_id"] or _is_space_owner(user_data["user_id"], deliberation.event.space)):
            raise HTTPException(status_code=403, detail={"code": "PEER_OPINION_FORBIDDEN", "content": "피어 의견 종합 요약을 조회할 권한이 없습니다."})

        ready, meta = await _finalize_peer_summaries_if_ready(
            session,
            deliberation=deliberation,
            trigger_user_id=int(user_data["user_id"]),
        )
        if not ready:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "PEER_OPINION_NOT_READY",
                    "content": "모든 피어 의견 제출 완료 또는 마감 시간 도달 후 종합 요약이 가능합니다.",
                    "meta": meta,
                },
            )
        await session.commit()
        await session.refresh(deliberation)

        approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
        aggregate = approval_context.get("peer_opinion_aggregate") if isinstance(approval_context.get("peer_opinion_aggregate"), dict) else {}
        response_body = aggregate.get("response_body") if isinstance(aggregate.get("response_body"), dict) else {}
        return GeneralDeliberationAggregateResponse(
            deliberation_id=deliberation.id,
            session_id=str(deliberation.id),
            status="SUCCESS" if (aggregate.get("response_status") == 200) else "FALLBACK",
            total_required=int(meta.get("total_required") or 0),
            submitted_count=int(meta.get("submitted_count") or 0),
            summary=response_body.get("summary") if isinstance(response_body, dict) else None,
            raw_response=response_body if isinstance(response_body, dict) else None,
        )
    raise HTTPException(status_code=500, detail={"code": "PEER_OPINION_AGGREGATE_FAILED", "content": "피어 의견 종합 요약 생성 중 오류가 발생했습니다."})


@router.get(
    "/{deliberation_id}/peer-opinions/aggregate-summary",
    response_model=GeneralDeliberationAggregateResponse,
    description=(
        "[화면ID: D3][화면명: ECS 의견 수집 결과 조회][FE] 저장된 피어 의견 종합 요약 결과를 조회합니다. "
        "제안자, 공간 등록자, 해당 숙의의 피어 의견 대상자가 조회할 수 있습니다. FE 재진입 시 사용합니다."
    ),
    openapi_extra={"summary": "피어 의견 종합 요약 조회", "x-summary-kr": "피어 의견 종합 요약 조회", "x-client-scope": "FE", "x-screen-ids": ["D3"]},
)
async def get_peer_opinions_aggregate_summary(
    deliberation_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        deliberation_stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        deliberation_result = await session.execute(deliberation_stmt)
        deliberation = deliberation_result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None or deliberation.event.space is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        my_opinion = await _get_my_peer_opinion(session, deliberation_id, user_data["user_id"])
        if not (
            deliberation.proposer_id == user_data["user_id"]
            or _is_space_owner(user_data["user_id"], deliberation.event.space)
            or my_opinion is not None
        ):
            raise HTTPException(status_code=403, detail={"code": "PEER_OPINION_FORBIDDEN", "content": "피어 의견 종합 요약을 조회할 권한이 없습니다."})

        approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
        aggregate = approval_context.get("peer_opinion_aggregate") if isinstance(approval_context.get("peer_opinion_aggregate"), dict) else {}
        response_body = aggregate.get("response_body") if isinstance(aggregate.get("response_body"), dict) else {}

        opinions_stmt = select(EventDeliberationPeerOpinion).where(
            EventDeliberationPeerOpinion.deliberation_id == deliberation_id,
            EventDeliberationPeerOpinion.deleted_at.is_(None),
        )
        opinions_result = await session.execute(opinions_stmt)
        opinions = list(opinions_result.scalars().all())
        total_required = len(opinions)
        submitted_count = sum(1 for opinion in opinions if opinion.status == "SUBMITTED")

        return GeneralDeliberationAggregateResponse(
            deliberation_id=deliberation.id,
            session_id=str(deliberation.id),
            status="SUCCESS" if aggregate else "PENDING",
            total_required=total_required,
            submitted_count=submitted_count,
            summary=response_body.get("summary") if isinstance(response_body, dict) else None,
            raw_response=response_body if isinstance(response_body, dict) else None,
        )
    raise HTTPException(status_code=500, detail={"code": "PEER_OPINION_AGGREGATE_FETCH_FAILED", "content": "피어 의견 종합 요약 조회 중 오류가 발생했습니다."})


@router.get(
    "/{deliberation_id}/proposer-review",
    response_model=ProposerDeliberationReviewResponse,
    description=(
        "[화면ID: D5][화면명: 숙의제안서 요약 + 옵션 A/B] 제안자가 피어 의견 취합 완료 후 확인하는 화면 API.\n"
        "summary(제안서 요약) + ecs 요약(피어 의견 취합) + 옵션 카드 데이터를 반환합니다."
    ),
    openapi_extra={"summary": "제안자 숙의 요약/옵션 조회", "x-summary-kr": "제안자 숙의 요약/옵션 조회", "x-screen-ids": ["D5"]},
)
async def get_proposer_review(
    deliberation_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _light_locale(locale, accept_language)
    async for session in get_async_db():
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event))
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        if deliberation.proposer_id != user_data["user_id"]:
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "제안자만 조회할 수 있습니다."})

        approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
        ecs_wrap = approval_context.get("peer_opinion_aggregate") if isinstance(approval_context.get("peer_opinion_aggregate"), dict) else {}
        ecs_summary = ecs_wrap.get("response_body") if isinstance(ecs_wrap.get("response_body"), dict) else None
        deliberate_wrap = approval_context.get("api_and_d_deliberate") if isinstance(approval_context.get("api_and_d_deliberate"), dict) else {}
        deliberate_response = deliberate_wrap.get("response_body") if isinstance(deliberate_wrap.get("response_body"), dict) else None
        option_summary = deliberate_response.get("summary") if isinstance(deliberate_response, dict) and isinstance(deliberate_response.get("summary"), dict) else None
        selected = approval_context.get("selected_option") if isinstance(approval_context.get("selected_option"), dict) else {}
        proposal_summary = _normalize_deliberation_summary_payload(deliberation.summary_payload)
        options = _build_option_cards(
            proposal_summary,
            ecs_summary,
            deliberate_response,
            deliberation.event,
            locale=response_locale,
        )
        selected_at = None
        selected_at_raw = selected.get("selected_at")
        if isinstance(selected_at_raw, str):
            try:
                selected_at = datetime.fromisoformat(selected_at_raw.replace("Z", "+00:00"))
            except Exception:
                selected_at = None

        return ProposerDeliberationReviewResponse(
            deliberation_id=deliberation.id,
            event_id=deliberation.event_id,
            status=deliberation.status,
            proposal_summary=_localize_light_payload(proposal_summary, response_locale),
            ecs_summary=_localize_light_payload(ecs_summary, response_locale),
            option_summary=_localize_light_payload(option_summary, response_locale),
            options=options,
            selected_option=selected.get("option") if isinstance(selected.get("option"), str) else None,
            selected_option_note=selected.get("note") if isinstance(selected.get("note"), str) else None,
            selected_at=selected_at,
        )
    raise HTTPException(status_code=500, detail={"code": "PROPOSER_REVIEW_FETCH_FAILED", "content": "제안자 요약 조회 중 오류가 발생했습니다."})


@router.post(
    "/{deliberation_id}/proposer-option-selection",
    response_model=ProposerDeliberationReviewResponse,
    description=(
        "[화면ID: D5, D9][화면명: 옵션 선택 제출 → 공간 제공자 최종 검토] 제안자가 옵션 A/B를 선택해 제출합니다.\n"
        "피어 의견 취합(`peer_opinion_aggregate`) 완료 후에만 선택할 수 있습니다. "
        "아직 취합 전이면 `PEER_OPINION_NOT_READY`를 반환합니다.\n"
        "선택 결과는 공간 제공자에게만 최종 검토 요청으로 전달되며, 피어에게는 결과 확정 전 알림이나 액션을 제공하지 않습니다."
    ),
    openapi_extra={"summary": "제안자 옵션 선택 제출", "x-summary-kr": "제안자 옵션 선택 제출", "x-screen-ids": ["D5", "D9"]},
)
async def submit_proposer_option_selection(
    deliberation_id: int,
    request: ProposerOptionSelectRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    now = datetime.utcnow()
    async for session in get_async_db():
        await policy_lock(session)
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .with_for_update(of=EventDeliberation).execution_options(populate_existing=True)
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None or deliberation.event.space is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        if deliberation.proposer_id != user_data["user_id"]:
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "제안자만 선택할 수 있습니다."})

        approval_context = _approval_context_copy(deliberation)
        aggregate = approval_context.get("peer_opinion_aggregate") if isinstance(approval_context.get("peer_opinion_aggregate"), dict) else None
        if deliberation.peer_response_target_count > 0 and aggregate is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "PEER_OPINION_NOT_READY",
                    "content": "피어 의견 취합 완료 후 옵션을 선택할 수 있습니다.",
                },
            )
        if deliberation.status not in {"REQUESTED", "IN_REVIEW"}:
            raise HTTPException(
                status_code=409,
                detail={"code": "PROPOSER_OPTION_NOT_AVAILABLE", "content": "현재 단계에서는 옵션을 다시 선택할 수 없습니다."},
            )
        if request.selected_option == "A":
            deliberate_wrap = approval_context.get("api_and_d_deliberate") or {}
            if isinstance(deliberate_wrap, dict):
                _read_general_option_capacity(deliberate_wrap.get("response_body"), "A")
        approval_context["selected_option"] = {
            "option": request.selected_option,
            "note": request.note,
            "selected_at": now.isoformat(),
            "selected_by": user_data["user_id"],
        }
        deliberation.approval_context = approval_context
        deliberation.status = "PROVIDER_DECISION_PENDING"
        deliberation.event.status = "deliberation_requested"
        deliberation.event.lifecycle_status = EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS

        owner_id = _space_owner_user_id(deliberation.event.space)
        if owner_id is not None:
            await _enqueue_general_deliberation_notification(
                session,
                user_id=owner_id,
                deliberation=deliberation,
                event=deliberation.event,
                action_code="GENERAL_DELIBERATION_PROVIDER_DECISION_REQUIRED",
                title="함께조정 최종 검토가 필요합니다",
                body=f"{request.selected_option}안을 검토하고 진행 여부를 결정해 주세요.",
            )

        await session.commit()
        await session.refresh(deliberation)

        ecs_wrap = approval_context.get("peer_opinion_aggregate") if isinstance(approval_context.get("peer_opinion_aggregate"), dict) else {}
        ecs_summary = ecs_wrap.get("response_body") if isinstance(ecs_wrap.get("response_body"), dict) else None
        deliberate_wrap = approval_context.get("api_and_d_deliberate") if isinstance(approval_context.get("api_and_d_deliberate"), dict) else {}
        deliberate_response = deliberate_wrap.get("response_body") if isinstance(deliberate_wrap.get("response_body"), dict) else None
        option_summary = deliberate_response.get("summary") if isinstance(deliberate_response, dict) and isinstance(deliberate_response.get("summary"), dict) else None
        proposal_summary = _normalize_deliberation_summary_payload(deliberation.summary_payload)
        return ProposerDeliberationReviewResponse(
            deliberation_id=deliberation.id,
            event_id=deliberation.event_id,
            status=deliberation.status,
            proposal_summary=proposal_summary,
            ecs_summary=ecs_summary,
            option_summary=option_summary,
            options=_build_option_cards(
                proposal_summary,
                ecs_summary,
                deliberate_response,
                deliberation.event,
                locale=_deliberation_locale(deliberation),
            ),
            selected_option=request.selected_option,
            selected_option_note=request.note,
            selected_at=now,
        )
    raise HTTPException(status_code=500, detail={"code": "PROPOSER_OPTION_SUBMIT_FAILED", "content": "옵션 선택 제출 중 오류가 발생했습니다."})


@router.post(
    "/{deliberation_id}/provider-decision",
    response_model=DeliberationResponse,
    description=(
        "[함께조정] 공간 제공자의 최종 결정 API. A안은 진행/전체 거절만 가능하며, "
        "B안에서만 조건부 진행을 선택할 수 있습니다."
    ),
    openapi_extra={"summary": "함께조정 공간 제공자 최종 결정", "x-summary-kr": "함께조정 공간 제공자 최종 결정"},
)
async def submit_general_deliberation_provider_decision(
    deliberation_id: int,
    request: GeneralDeliberationProviderDecisionRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    now = datetime.utcnow()
    async for session in get_async_db():
        deliberation = (
            await session.execute(
                select(EventDeliberation)
                .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
                .with_for_update(of=EventDeliberation).execution_options(populate_existing=True)
                .options(
                    selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
                    selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
                )
            )
        ).scalar_one_or_none()
        if deliberation is None or deliberation.event is None or deliberation.event.space is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        event = deliberation.event
        if not _is_space_owner(int(user_data["user_id"]), event.space):
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "공간 제공자만 최종 결정할 수 있습니다."})
        if deliberation.status != "PROVIDER_DECISION_PENDING":
            raise HTTPException(status_code=409, detail={"code": "PROVIDER_DECISION_NOT_AVAILABLE", "content": "공간 제공자 결정 대기 상태가 아닙니다."})

        approval_context = _approval_context_copy(deliberation)
        selected = approval_context.get("selected_option") if isinstance(approval_context.get("selected_option"), dict) else {}
        selected_option = str(selected.get("option") or "").upper()
        if selected_option not in {"A", "B"}:
            raise HTTPException(status_code=409, detail={"code": "SELECTED_OPTION_REQUIRED", "content": "제안자의 A/B안 선택이 필요합니다."})

        condition_content = (request.condition_content or "").strip()
        condition_scope = (request.condition_scope or "").strip()
        if request.decision == "CONDITIONAL_PROCEED":
            if selected_option != "B":
                raise HTTPException(status_code=422, detail={"code": "CONDITIONAL_PROCEED_B_ONLY", "content": "조건부 진행은 B안에서만 선택할 수 있습니다."})
            if not condition_content or not condition_scope:
                raise HTTPException(status_code=422, detail={"code": "CONDITION_CONTENT_AND_SCOPE_REQUIRED", "content": "조건 내용과 적용 대상/범위를 모두 입력해 주세요."})

            expires_at = now + timedelta(hours=24)
            approval_context["provider_decision"] = {
                "decision": request.decision,
                "comment": (request.comment or "").strip() or None,
                "condition_content": condition_content,
                "condition_scope": condition_scope,
                "decided_at": now.isoformat(),
                "decided_by": int(user_data["user_id"]),
                "condition_consent_expires_at": expires_at.isoformat(),
            }
            approval_context["conditional_proposal"] = {
                "selected_option": "B",
                "condition_content": condition_content,
                "condition_scope": condition_scope,
                "updated_at": now.isoformat(),
            }
            deliberation.approval_context = approval_context
            deliberation.status = "PROPOSER_CONDITION_PENDING"
            await _enqueue_general_deliberation_notification(
                session,
                user_id=int(deliberation.proposer_id),
                deliberation=deliberation,
                event=event,
                action_code="GENERAL_DELIBERATION_CONDITION_CONSENT_REQUIRED",
                title="함께조정 조건 동의가 필요합니다",
                body=f"{event.title}의 추가 조건을 확인하고 24시간 안에 동의해 주세요.",
            )
        elif request.decision == "PROCEED":
            deliberate_wrap = approval_context.get("api_and_d_deliberate") if isinstance(approval_context.get("api_and_d_deliberate"), dict) else {}
            deliberate_response = deliberate_wrap.get("response_body") if isinstance(deliberate_wrap.get("response_body"), dict) else None
            await _validate_general_option_capacity(session, event, selected_option, deliberate_response)
            selected["applied_event_adjustments"] = _apply_selected_general_option_adjustments(
                event=event,
                selected_option=selected_option,
                deliberate_response=deliberate_response,
                approval_context=approval_context,
            )
            approval_context["selected_option"] = selected
            approval_context["provider_decision"] = {
                "decision": request.decision,
                "comment": (request.comment or "").strip() or None,
                "decided_at": now.isoformat(),
                "decided_by": int(user_data["user_id"]),
            }
            approval_context["final_result"] = {"outcome": "PROCEED", "finalized_at": now.isoformat()}
            deliberation.approval_context = approval_context
            deliberation.status = "COMPLETED"
            deliberation.completed_at = now
            _approve_schedule_exception_for_event(
                event,
                deliberation_id=int(deliberation.id),
                approval_type="GENERAL_DELIBERATION",
                approved_at=now,
            )
            event.status = "risk_completed"
            set_event_lifecycle_from_policy_status(event)
            record_approved_conditions(event, deliberation)
            await _notify_general_deliberation_final_result(session, deliberation=deliberation, event=event, outcome="진행 가능")
            await enqueue_local_rule_change_proposal_notification(session, deliberation=deliberation, space=event.space)
        else:
            approval_context["provider_decision"] = {
                "decision": request.decision,
                "comment": (request.comment or "").strip() or None,
                "decided_at": now.isoformat(),
                "decided_by": int(user_data["user_id"]),
            }
            approval_context["final_result"] = {"outcome": "REJECTED", "finalized_at": now.isoformat()}
            deliberation.approval_context = approval_context
            deliberation.status = "REJECTED"
            deliberation.completed_at = now
            event.status = "rejected"
            event.lifecycle_status = EVENT_LIFECYCLE_REJECTED
            await _notify_general_deliberation_final_result(session, deliberation=deliberation, event=event, outcome="전체 거절")

        await session.commit()
        await session.refresh(deliberation)
        return _deliberation_to_response(deliberation, viewer_user_id=int(user_data["user_id"]))
    raise HTTPException(status_code=500, detail={"code": "GENERAL_DELIBERATION_PROVIDER_DECISION_FAILED", "content": "공간 제공자 최종 결정 처리 중 오류가 발생했습니다."})


@router.post(
    "/{deliberation_id}/condition-consent",
    response_model=DeliberationResponse,
    description="[함께조정] B안 조건부 진행에 대한 제안자 동의 API. 거절 또는 24시간 만료 시 제안은 철회됩니다.",
    openapi_extra={"summary": "함께조정 조건 동의", "x-summary-kr": "함께조정 조건 동의"},
)
async def submit_general_deliberation_condition_consent(
    deliberation_id: int,
    request: GeneralDeliberationConditionConsentRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    now = datetime.utcnow()
    async for session in get_async_db():
        deliberation = (
            await session.execute(
                select(EventDeliberation)
                .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
                .options(
                    selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
                    selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
                    selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_outcome_affordances).selectinload(SpaceOutcomeAffordance.outcome_affordance),
                )
            )
        ).scalar_one_or_none()
        if deliberation is None or deliberation.event is None or deliberation.event.space is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        event = deliberation.event
        if int(deliberation.proposer_id) != int(user_data["user_id"]):
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "제안자만 조건 동의 여부를 결정할 수 있습니다."})
        if deliberation.status != "PROPOSER_CONDITION_PENDING":
            raise HTTPException(status_code=409, detail={"code": "CONDITION_CONSENT_NOT_AVAILABLE", "content": "조건 동의 대기 상태가 아닙니다."})

        approval_context = _approval_context_copy(deliberation)
        provider_decision = approval_context.get("provider_decision") if isinstance(approval_context.get("provider_decision"), dict) else {}
        expires_at_raw = provider_decision.get("condition_consent_expires_at")
        try:
            expires_at = datetime.fromisoformat(str(expires_at_raw).replace("Z", "+00:00")).replace(tzinfo=None)
        except (TypeError, ValueError):
            expires_at = now
        if now >= expires_at or not request.consent:
            reason = "CONDITION_CONSENT_EXPIRED" if now >= expires_at else "CONDITION_CONSENT_DECLINED"
            _set_general_deliberation_withdrawn(deliberation, event, now=now, reason=reason)
            await _notify_general_deliberation_final_result(session, deliberation=deliberation, event=event, outcome="제안 철회")
        else:
            condition_content = str(provider_decision.get("condition_content") or "").strip()
            condition_scope = str(provider_decision.get("condition_scope") or "").strip()
            approved_schedule_exception = None
            if provider_decision.get("decision") == "CONDITIONAL_PROCEED" and _is_space_owner(provider_decision.get("decided_by"), event.space):
                approved_schedule_exception = event_schedule_availability_code(event.space, event)
            risk_result, policy_result, passed = _general_deliberation_reverification(
                event,
                condition_content=condition_content,
                condition_scope=condition_scope,
                approved_schedule_exception=approved_schedule_exception,
            )
            approval_context["condition_consent"] = {"consented_at": now.isoformat(), "consented_by": int(user_data["user_id"])}
            approval_context["reverification"] = {
                "requested_at": now.isoformat(),
                "risk_result": risk_result,
                "policy_result": policy_result,
                "passed": passed,
            }
            if passed:
                deliberate_wrap = approval_context.get("api_and_d_deliberate") if isinstance(approval_context.get("api_and_d_deliberate"), dict) else {}
                deliberate_response = deliberate_wrap.get("response_body") if isinstance(deliberate_wrap.get("response_body"), dict) else None
                selected = approval_context.get("selected_option") if isinstance(approval_context.get("selected_option"), dict) else {}
                selected["applied_event_adjustments"] = _apply_selected_general_option_adjustments(
                    event=event,
                    selected_option="B",
                    deliberate_response=deliberate_response,
                    approval_context=approval_context,
                )
                approval_context["selected_option"] = selected
                approval_context["final_result"] = {"outcome": "CONDITIONAL_PROCEED", "finalized_at": now.isoformat()}
                deliberation.status = "COMPLETED"
                deliberation.completed_at = now
                deliberation.risk_score = risk_result.get("risk_score")
                deliberation.risk_class = risk_result.get("risk_class")
                event.risk_assess_result = risk_result
                event.proposal_check_result = policy_result
                _approve_schedule_exception_for_event(event, deliberation_id=int(deliberation.id), approval_type="GENERAL_DELIBERATION", approved_at=now)
                event.proposal_check_status = "AUTO_PASS"
                event.mismatch_count = int(policy_result.get("mismatch_count") or 0)
                event.status = "risk_completed"
                set_event_lifecycle_from_policy_status(event)
                deliberation.approval_context = approval_context
                record_approved_conditions(event, deliberation)
                await _notify_general_deliberation_final_result(session, deliberation=deliberation, event=event, outcome="조건부 진행")
                await enqueue_local_rule_change_proposal_notification(session, deliberation=deliberation, space=event.space)
            else:
                provider_decision["reverification_failed_at"] = now.isoformat()
                approval_context["provider_decision"] = provider_decision
                deliberation.status = "PROVIDER_DECISION_PENDING"
                event.status = "deliberation_requested"
                event.lifecycle_status = EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS
                owner_id = _space_owner_user_id(event.space)
                if owner_id is not None:
                    await _enqueue_general_deliberation_notification(
                        session,
                        user_id=owner_id,
                        deliberation=deliberation,
                        event=event,
                        action_code="GENERAL_DELIBERATION_REVERIFICATION_FAILED",
                        title="함께조정 재검증 결과를 확인해 주세요",
                        body=f"{event.title}의 조건부 진행 재검증이 통과하지 않아 최종 검토 단계로 돌아갔습니다.",
                    )
            deliberation.approval_context = approval_context

        await session.commit()
        await session.refresh(deliberation)
        return _deliberation_to_response(deliberation, viewer_user_id=int(user_data["user_id"]))
    raise HTTPException(status_code=500, detail={"code": "GENERAL_DELIBERATION_CONDITION_CONSENT_FAILED", "content": "조건 동의 처리 중 오류가 발생했습니다."})


@router.get(
    "/{deliberation_id}/peer-selected-option",
    response_model=PeerSelectedOptionViewResponse,
    description="[화면ID: D7-1][화면명: 검토자가 제안자 선택 옵션 확인] 공간 관리자/피어 검토자가 제안자 선택 옵션(A/B)을 확인하는 화면 API.",
    openapi_extra={"summary": "피어용 제안자 선택 옵션 조회", "x-summary-kr": "피어용 제안자 선택 옵션 조회", "x-screen-ids": ["D7-1"]},
)
async def get_peer_selected_option(
    deliberation_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _light_locale(locale, accept_language)
    async for session in get_async_db():
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})

        is_owner = deliberation.event.space is not None and _is_space_owner(int(user_data["user_id"]), deliberation.event.space)
        if deliberation.proposer_id != user_data["user_id"] and not is_owner:
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "조회 권한이 없습니다."})

        approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
        selected = approval_context.get("selected_option") if isinstance(approval_context.get("selected_option"), dict) else {}
        selected_at = None
        selected_at_raw = selected.get("selected_at")
        if isinstance(selected_at_raw, str):
            try:
                selected_at = datetime.fromisoformat(selected_at_raw.replace("Z", "+00:00"))
            except Exception:
                selected_at = None

        proposer_name = None
        proposer_stmt = select(User).where(User.id == deliberation.proposer_id, User.deleted_at.is_(None))
        proposer_result = await session.execute(proposer_stmt)
        proposer = proposer_result.scalar_one_or_none()
        if proposer is not None:
            proposer_name = proposer.nickname or proposer.email

        ecs_wrap = approval_context.get("peer_opinion_aggregate") if isinstance(approval_context.get("peer_opinion_aggregate"), dict) else {}
        ecs_summary = ecs_wrap.get("response_body") if isinstance(ecs_wrap.get("response_body"), dict) else None
        deliberate_wrap = approval_context.get("api_and_d_deliberate") if isinstance(approval_context.get("api_and_d_deliberate"), dict) else {}
        deliberate_response = deliberate_wrap.get("response_body") if isinstance(deliberate_wrap.get("response_body"), dict) else None
        option_summary = deliberate_response.get("summary") if isinstance(deliberate_response, dict) and isinstance(deliberate_response.get("summary"), dict) else None
        proposal_summary = _normalize_deliberation_summary_payload(deliberation.summary_payload)
        options = _build_option_cards(
            proposal_summary,
            ecs_summary,
            deliberate_response,
            deliberation.event,
            locale=response_locale,
        )
        selected_option = selected.get("option") if isinstance(selected.get("option"), str) else None
        selected_detail = next((option for option in options if option.option_code == selected_option), None)

        return PeerSelectedOptionViewResponse(
            reservation_contact=reservation_contact_for_owner(deliberation.event, deliberation.event.space, int(user_data["user_id"])),
            deliberation_id=deliberation.id,
            event_id=deliberation.event_id,
            selected_option=selected_option,
            selected_option_note=selected.get("note") if isinstance(selected.get("note"), str) else None,
            selected_at=selected_at,
            proposer_id=deliberation.proposer_id,
            proposer_name=proposer_name,
            option_summary=_localize_light_payload(option_summary, response_locale),
            options=options,
            selected_option_detail=selected_detail,
        )
    raise HTTPException(status_code=500, detail={"code": "PEER_SELECTED_OPTION_FETCH_FAILED", "content": "선택 옵션 조회 중 오류가 발생했습니다."})


@router.get(
    "/{deliberation_id}/final-preview",
    response_model=D9ProposalFinalPreviewResponse,
    description=(
        "[화면ID: D9][화면명: 제안서 요약/미리보기] 화면 전용 API.\n"
        "제안자가 옵션(A/B) 선택 후 최종 검토 카드, 활동 요약, 리스크 정보를 한 번에 제공합니다."
    ),
    openapi_extra={"summary": "D9 제안서 최종 미리보기", "x-summary-kr": "D9 제안서 최종 미리보기", "x-screen-ids": ["D9"]},
)
async def get_d9_final_preview(
    deliberation_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _light_locale(locale, accept_language)
    async for session in get_async_db():
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None or deliberation.event is None or deliberation.event.space is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})

        # 제안자 또는 공간등록자만 허용
        if not (deliberation.proposer_id == user_data["user_id"] or _is_space_owner(user_data["user_id"], deliberation.event.space)):
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "D9 화면을 조회할 권한이 없습니다."})

        event = deliberation.event
        approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
        selected = approval_context.get("selected_option") if isinstance(approval_context.get("selected_option"), dict) else {}
        selected_at = None
        selected_at_raw = selected.get("selected_at")
        if isinstance(selected_at_raw, str):
            try:
                selected_at = datetime.fromisoformat(selected_at_raw.replace("Z", "+00:00"))
            except Exception:
                selected_at = None

        template_name = approval_context.get("rule_template") if isinstance(approval_context.get("rule_template"), str) else None
        proposal_summary = _normalize_deliberation_summary_payload(deliberation.summary_payload) or {}
        proposal_title = str(proposal_summary.get("title") or event.title)
        deliberate_wrap = approval_context.get("api_and_d_deliberate") if isinstance(approval_context.get("api_and_d_deliberate"), dict) else {}
        deliberate_response = deliberate_wrap.get("response_body") if isinstance(deliberate_wrap.get("response_body"), dict) else None
        selected_option = selected.get("option") if isinstance(selected.get("option"), str) else None
        applied_event_adjustments = selected.get("applied_event_adjustments") if isinstance(selected.get("applied_event_adjustments"), dict) else {}
        baseline = applied_event_adjustments.get("baseline") if isinstance(applied_event_adjustments.get("baseline"), dict) else {}
        baseline_capacity = _general_option_positive_integer(baseline.get("expected_participants"))
        current_version, proposed_version = _general_deliberation_version_cards(
            event=event,
            deliberate_response=deliberate_response,
            selected_option=selected_option,
            locale=response_locale,
            current_max_capacity_override=baseline_capacity,
        )

        applied_rule_card = D9AppliedRuleCard(
            title=_localize_light_text(proposal_title, response_locale) if response_locale == "en" else proposal_title,
            badge=("Temporary" if selected.get("option") == "B" else "Immediate") if response_locale == "en" else ("임시적용" if selected.get("option") == "B" else "즉시적용"),
            description="Status batch and application policy summary" if response_locale == "en" else "상태 배치 및 적용 정책 요약",
        )
        review_result_card = D9ReviewResultCard(
            title=_localize_light_text(proposal_title, response_locale) if response_locale == "en" else proposal_title,
            status_label=("No issues" if event.status == "risk_completed" else "Additional review") if response_locale == "en" else ("문제 없음" if event.status == "risk_completed" else "추가 검토"),
            description="Proposal review result based on space rules and operating conditions"
            if response_locale == "en"
            else "제안서 검토 결과(공간 규칙/운영 조건 기준)",
        )

        schedule_time = ""
        if event.time_slots and isinstance(event.time_slots, list):
            schedule_time = ", ".join([str(slot) for slot in event.time_slots if slot is not None])
        elif event.start_time and event.end_time:
            schedule_time = f"{event.start_time}~{event.end_time}"

        activity_preview = D9ActivityPreview(
            title=event.title,
            categories=[str(_localize_light_text(category, response_locale) or category) for category in (event.categories or [])]
            if response_locale == "en"
            else event.categories or [],
            schedule_date=event.activity_date,
            schedule_time=schedule_time or None,
            expected_participants=event.expected_participants,
            equipment_types=[str(_localize_light_text(item, response_locale) or item) for item in (event.equipment_types or [])]
            if response_locale == "en"
            else event.equipment_types or [],
            noise_level=_localize_light_text(event.noise_level, response_locale) if response_locale == "en" else event.noise_level,
            food_policy=_localize_light_text(event.food_policy, response_locale) if response_locale == "en" else event.food_policy,
            alcohol_policy=_localize_light_text(event.alcohol_policy, response_locale) if response_locale == "en" else event.alcohol_policy,
            description=_localize_light_text(event.purpose, response_locale) if response_locale == "en" else event.purpose,
        )

        return D9ProposalFinalPreviewResponse(
            deliberation_id=deliberation.id,
            event_id=event.id,
            selected_option=selected_option,
            selected_option_note=selected.get("note") if isinstance(selected.get("note"), str) else None,
            selected_at=selected_at,
            template_name=template_name,
            applied_rule_card=applied_rule_card,
            review_result_card=review_result_card,
            current_version=current_version,
            proposed_version=proposed_version,
            activity_preview=activity_preview,
            risk_score=float(deliberation.risk_score) if deliberation.risk_score is not None else None,
            risk_class=deliberation.risk_class,
            can_apply_activity=(event.status == "risk_completed"),
        )
    raise HTTPException(status_code=500, detail={"code": "D9_PREVIEW_FETCH_FAILED", "content": "D9 미리보기 조회 중 오류가 발생했습니다."})


@router.get(
    "/events/{event_id}",
    response_model=DeliberationResponse,
    description=(
        "[화면ID: D2, D5, D9][화면명: 일반 숙의 상세 재진입] 이벤트 ID 기준으로 일반 숙의를 조회합니다. "
        "경량 숙의는 이 API가 아니라 `/api/deliberations/events/{event_id}/light-review/proposal-view`를 사용해야 하며, "
        "경량 이벤트로 호출하면 `LIGHT_DELIBERATION_REVIEW_REQUIRED`를 반환합니다."
    ),
    openapi_extra={"summary": "이벤트 기준 숙의 조회", "x-summary-kr": "이벤트 기준 숙의 조회", "x-screen-ids": ["C12-4", "D2", "D5", "D9"]},
)
async def get_deliberation_by_event(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _light_locale(locale, accept_language)
    async for session in get_async_db():
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.event_id == event_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        event = deliberation.event
        if event is None or event.deleted_at is not None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        if event is not None and _is_light_review_eligible_event(event):
            _raise_light_review_redirect(event)

        if not await _can_access_general_deliberation(session, deliberation=deliberation, user_id=int(user_data["user_id"]), event=event):
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "숙의를 조회할 권한이 없습니다."})

        return _deliberation_to_response(
            deliberation,
            viewer_user_id=int(user_data["user_id"]),
            include_reservation_contact=True,
            locale=response_locale,
        )
    raise HTTPException(status_code=500, detail={"code": "DELIBERATION_FETCH_FAILED", "content": "숙의 조회 중 오류가 발생했습니다."})


@router.get(
    "/{deliberation_id}",
    response_model=DeliberationResponse,
    description=(
        "[화면ID: D2, D3, D4, D5, D7-1, D9][화면명: 일반 숙의 상세 재진입] 숙의 ID 단건 조회 API. "
        "경량 숙의는 `/api/deliberations/{deliberation_id}/light-review` 또는 "
        "`/api/deliberations/events/{event_id}/light-review/proposal-view`를 사용해야 하며, "
        "경량 이벤트로 호출하면 `LIGHT_DELIBERATION_REVIEW_REQUIRED`를 반환합니다."
    ),
    openapi_extra={"summary": "숙의 ID 조회", "x-summary-kr": "숙의 ID 조회", "x-screen-ids": ["C12-4", "D2", "D3", "D4", "D5", "D7-1", "D9"]},
)
async def get_deliberation_by_id(
    deliberation_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _light_locale(locale, accept_language)
    async for session in get_async_db():
        stmt = (
            select(EventDeliberation)
            .where(EventDeliberation.id == deliberation_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event).selectinload(Event.space).selectinload(Space.space_rule_sets))
        )
        result = await session.execute(stmt)
        deliberation = result.scalar_one_or_none()
        if deliberation is None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        event = deliberation.event
        if event is None or event.deleted_at is not None:
            raise HTTPException(status_code=404, detail={"code": "DELIBERATION_NOT_FOUND", "content": "숙의를 찾을 수 없습니다."})
        if event is not None and _is_light_review_eligible_event(event):
            _raise_light_review_redirect(event)
        if not await _can_access_general_deliberation(session, deliberation=deliberation, user_id=int(user_data["user_id"]), event=event):
            raise HTTPException(status_code=403, detail={"code": "DELIBERATION_FORBIDDEN", "content": "숙의를 조회할 권한이 없습니다."})
        return _deliberation_to_response(
            deliberation,
            viewer_user_id=int(user_data["user_id"]),
            include_reservation_contact=True,
            locale=response_locale,
        )
    raise HTTPException(status_code=500, detail={"code": "DELIBERATION_FETCH_FAILED", "content": "숙의 조회 중 오류가 발생했습니다."})
