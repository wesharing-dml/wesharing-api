from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any
import logging

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.badges import Badge, UserBadge
from app.models.event_deliberations import EventDeliberation
from app.models.event_deliberation_peer_opinions import EventDeliberationPeerOpinion
from app.models.event_participants import EventParticipant
from app.models.events import Event
from app.models.peer_group_members import PeerGroupMember
from app.models.push_notifications import PushNotification
from app.models.event_reviews import EventReview
from app.schemas.notifications import PushNotificationType
from app.i18n.messages import translate, translations
from app.services.push_notification_service import enqueue_push_notification


logger = logging.getLogger(__name__)


BADGE_DEFAULTS: list[dict[str, Any]] = [
    {
        "code": "VERIFICATION_COMPLETED",
        "badge_name": "검증완료",
        "category": "COMMUNITY_TRUST",
        "description": "공간 또는 재능 관계기반 검증 완료",
        "condition": {"relation_based_verification_approved": True},
        "system_benefits": {"verified_profile_signal": True},
        "governance_benefits": {"trusted_member": True},
    },
    {
        "code": "LOCAL_REGULAR",
        "badge_name": "우리동네 단골",
        "category": "PEER_ENTRY",
        "description": "동일 공간 3회 참여, 문제 없음",
        "condition": {"same_space_participation_min": 3, "no_issue": True},
        "maintain_condition": {"recent_issue_free": True},
        "system_benefits": {"peer_group_button_enabled": True, "space_recommendation_weight": 1.2, "booking_priority": True},
        "governance_benefits": {"peer_group_apply_enabled": True},
    },
    {
        "code": "PERFECT_RECORD",
        "badge_name": "신뢰의 아이콘",
        "category": "COMMUNITY_TRUST",
        "description": "최근 3회 이상 활동 문제 없음",
        "condition": {"recent_issue_free_activities_min": 3},
        "system_benefits": {"trust_signal": "HIGH", "invite_candidate": True},
        "governance_benefits": {"trusted_member": True},
    },
    {
        "code": "QUICK_RESPONDER",
        "badge_name": "빛의 속도",
        "category": "COMMUNITY_TRUST",
        "description": "최근 응답 2회 이상 모두 3시간 이내",
        "condition": {"response_count_min": 2, "max_response_hours": 3},
        "system_benefits": {"fast_responder_label": True},
        "governance_benefits": {"review_request_priority": True},
    },
    {
        "code": "STEWARDSHIP",
        "badge_name": "커뮤니티 수호자",
        "category": "CARE_STEWARDSHIP",
        "description": "피어 그룹 승인 + 숙의 참여/검토 누적",
        "condition": {"peer_group_member": True, "deliberation_activity_min": 2},
        "system_benefits": {"steward_candidate": True},
        "governance_benefits": {"rule_feedback_participation": True},
    },
    {
        "code": "COMMUNITY_BUILDER",
        "badge_name": "커뮤니티 빌더",
        "category": "OUTCOME",
        "description": "커뮤니티 이벤트 2회 이상",
        "condition": {"outcome": "community", "event_count_min": 2},
        "system_benefits": {"community_event_recommendation": True},
    },
    {
        "code": "CULTURE_HOST",
        "badge_name": "문화 호스트",
        "category": "OUTCOME",
        "description": "문화/창작 이벤트 2회 이상",
        "condition": {"outcome": "culture", "event_count_min": 2},
        "system_benefits": {"culture_space_priority": True},
    },
    {
        "code": "KNOWLEDGE_SHARER",
        "badge_name": "지식 나눔이",
        "category": "OUTCOME",
        "description": "워크숍/교육 이벤트 2회 이상",
        "condition": {"outcome": "knowledge", "event_count_min": 2},
        "system_benefits": {"education_program_recommendation": True},
    },
    {
        "code": "LOCAL_ECONOMY_CATALYST",
        "badge_name": "경제 활성화",
        "category": "OUTCOME",
        "description": "마켓/판매 이벤트 2회 이상",
        "condition": {"outcome": "local_economy", "event_count_min": 2},
        "system_benefits": {"local_economy_event_priority": True},
    },
    {
        "code": "CARE_NETWORKER",
        "badge_name": "돌봄 네트워커",
        "category": "OUTCOME",
        "description": "돌봄/사회 지원 이벤트 2회 이상",
        "condition": {"outcome": "care", "event_count_min": 2},
        "system_benefits": {"care_token_multiplier": 1.5},
    },
    {
        "code": "GREEN_HOST",
        "badge_name": "그린 호스트",
        "category": "OUTCOME",
        "description": "친환경 이벤트 2회 이상",
        "condition": {"outcome": "green", "event_count_min": 2},
        "system_benefits": {"green_space_priority": True},
    },
]


def _issue_from_review(review: EventReview) -> bool:
    if review.space_suitability == "disappointing":
        return True
    return (review.operation_adjustment_feedback or "") in {"needed", "strongly_needed"}


def _normalize_categories(categories: list[Any] | None) -> list[str]:
    if not isinstance(categories, list):
        return []
    return [str(category).strip().lower() for category in categories if str(category).strip()]


def _count_outcome_categories(event_categories: dict[int, list[str]]) -> dict[str, int]:
    mapping = {
        "community": ("커뮤니티", "community"),
        "culture": ("문화", "창작", "culture", "art"),
        "knowledge": ("워크숍", "교육", "강연", "지식", "workshop", "education"),
        "local_economy": ("마켓", "판매", "market", "shop"),
        "care": ("돌봄", "사회 지원", "care"),
        "green": ("친환경", "환경", "지속가능", "green", "eco"),
    }
    result = {key: 0 for key in mapping}
    for categories in event_categories.values():
        text = " ".join(categories)
        for outcome, keywords in mapping.items():
            if any(keyword.lower() in text for keyword in keywords):
                result[outcome] += 1
    return result


async def upsert_default_badges(session: AsyncSession) -> list[Badge]:
    existing_stmt = select(Badge).where(Badge.deleted_at.is_(None))
    existing_result = await session.execute(existing_stmt)
    existing = {badge.code: badge for badge in existing_result.scalars().all()}

    rows: list[Badge] = []
    for payload in BADGE_DEFAULTS:
        badge = existing.get(payload["code"])
        if badge:
            badge.badge_name = payload["badge_name"]
            badge.category = payload.get("category")
            badge.description = payload.get("description")
            badge.condition = payload.get("condition")
            badge.maintain_condition = payload.get("maintain_condition")
            badge.system_benefits = payload.get("system_benefits")
            badge.governance_benefits = payload.get("governance_benefits")
            badge.is_active = True
            rows.append(badge)
            continue

        new_badge = Badge(
            code=payload["code"],
            badge_name=payload["badge_name"],
            category=payload.get("category"),
            description=payload.get("description"),
            condition=payload.get("condition"),
            maintain_condition=payload.get("maintain_condition"),
            system_benefits=payload.get("system_benefits"),
            governance_benefits=payload.get("governance_benefits"),
            is_active=True,
        )
        session.add(new_badge)
        rows.append(new_badge)

    await session.flush()
    return rows


async def award_verification_completed_badge(
    session: AsyncSession,
    *,
    user_id: int,
    verification_kind: str,
    verification_request_id: int,
    target_id: int | None = None,
) -> bool:
    now = datetime.utcnow()
    badge_result = await session.execute(
        select(Badge).where(
            Badge.code == "VERIFICATION_COMPLETED",
        )
    )
    badge = badge_result.scalar_one_or_none()
    if badge is None:
        badge = Badge(
            code="VERIFICATION_COMPLETED",
            badge_name="검증완료",
            category="COMMUNITY_TRUST",
            description="공간 또는 재능 관계기반 검증 완료",
            condition={"relation_based_verification_approved": True},
            system_benefits={"verified_profile_signal": True},
            governance_benefits={"trusted_member": True},
            is_active=True,
        )
        session.add(badge)
        await session.flush()
    else:
        badge.deleted_at = None
        badge.is_active = True

    existing_result = await session.execute(
        select(UserBadge).where(
            UserBadge.user_id == int(user_id),
            UserBadge.badge_id == int(badge.id),
        )
    )
    existing = existing_result.scalar_one_or_none()
    evidence = {
        "verification_kind": verification_kind,
        "verification_request_id": int(verification_request_id),
        "target_id": int(target_id) if target_id is not None else None,
        "awarded_reason": "RELATION_BASED_VERIFICATION_APPROVED",
    }
    if existing is None:
        session.add(
            UserBadge(
                user_id=int(user_id),
                badge_id=int(badge.id),
                status="EARNED",
                source="AUTO",
                evidence=evidence,
                is_visible_on_profile=True,
                earned_at=now,
            )
        )
        await session.flush()
        return True

    existing.evidence = evidence
    changed = False
    if existing.deleted_at is not None:
        existing.deleted_at = None
        changed = True
    if existing.status != "EARNED":
        existing.status = "EARNED"
        existing.revoked_at = None
        existing.earned_at = existing.earned_at or now
        existing.source = existing.source or "AUTO"
        changed = True
    if existing.is_visible_on_profile is not True:
        existing.is_visible_on_profile = True
        changed = True
    if existing.earned_at is None:
        existing.earned_at = now
        changed = True
    if changed:
        await session.flush()
        return True

    await session.flush()
    return False


async def evaluate_and_award_badges(session: AsyncSession, user_id: int) -> list[str]:
    now = datetime.utcnow()

    badge_stmt = select(Badge).where(Badge.deleted_at.is_(None), Badge.is_active.is_(True))
    badge_result = await session.execute(badge_stmt)
    badges = list(badge_result.scalars().all())
    badge_by_code = {badge.code: badge for badge in badges}

    user_badge_stmt = select(UserBadge).where(UserBadge.user_id == user_id, UserBadge.deleted_at.is_(None))
    user_badge_result = await session.execute(user_badge_stmt)
    user_badges = list(user_badge_result.scalars().all())
    user_badge_by_badge_id = {row.badge_id: row for row in user_badges}

    participant_stmt = (
        select(Event.id, Event.space_id, Event.categories)
        .join(EventParticipant, EventParticipant.event_id == Event.id)
        .where(
            EventParticipant.user_id == user_id,
            EventParticipant.deleted_at.is_(None),
            EventParticipant.application_status != "CANCELLED",
            Event.deleted_at.is_(None),
        )
    )
    participant_result = await session.execute(participant_stmt)
    participant_rows = participant_result.all()
    space_event_ids: dict[int, list[int]] = defaultdict(list)
    event_categories: dict[int, list[str]] = {}
    for event_id, space_id, categories in participant_rows:
        if isinstance(space_id, int):
            space_event_ids[space_id].append(int(event_id))
        event_categories[int(event_id)] = _normalize_categories(categories)
    # Outcome 배지는 참여뿐 아니라 사용자가 주최한 이벤트도 반영
    proposer_stmt = select(Event.id, Event.categories).where(Event.proposer_id == user_id, Event.deleted_at.is_(None))
    proposer_result = await session.execute(proposer_stmt)
    proposer_rows = proposer_result.all()
    for event_id, categories in proposer_rows:
        event_categories.setdefault(int(event_id), _normalize_categories(categories))

    all_activity_event_ids = set(event_categories.keys())

    review_stmt = select(EventReview).where(EventReview.user_id == user_id, EventReview.deleted_at.is_(None))
    review_result = await session.execute(review_stmt)
    reviews = list(review_result.scalars().all())
    issue_event_ids = {review.event_id for review in reviews if _issue_from_review(review)}

    recent_participation_stmt = (
        select(EventParticipant.event_id)
        .where(
            EventParticipant.user_id == user_id,
            EventParticipant.deleted_at.is_(None),
            EventParticipant.application_status != "CANCELLED",
        )
        .order_by(EventParticipant.created_at.desc())
        .limit(3)
    )
    recent_participation_result = await session.execute(recent_participation_stmt)
    recent_event_ids = [int(row[0]) for row in recent_participation_result.all()]
    recent_no_issue = len(recent_event_ids) >= 3 and all(event_id not in issue_event_ids for event_id in recent_event_ids)

    fast_noti_stmt = (
        select(PushNotification.created_at, PushNotification.read_at)
        .where(
            PushNotification.user_id == user_id,
            PushNotification.deleted_at.is_(None),
            PushNotification.is_read.is_(True),
            PushNotification.read_at.is_not(None),
            PushNotification.notification_type.in_(
                ["DELIBERATION_REQUESTED", "EVENT_STATUS_CHANGED", "EVENT_REVIEW_REQUEST", "BOOKING_STATUS_CHANGED"]
            ),
        )
        .order_by(PushNotification.created_at.desc())
        .limit(2)
    )
    fast_noti_result = await session.execute(fast_noti_stmt)
    fast_rows = fast_noti_result.all()
    quick_responder = len(fast_rows) >= 2 and all(
        isinstance(read_at, datetime)
        and isinstance(created_at, datetime)
        and (read_at - created_at) <= timedelta(hours=3)
        for created_at, read_at in fast_rows
    )

    peer_member_stmt = select(func.count(PeerGroupMember.id)).where(
        PeerGroupMember.user_id == user_id,
        PeerGroupMember.status == "ACTIVE",
        PeerGroupMember.deleted_at.is_(None),
    )
    peer_member_count = int((await session.execute(peer_member_stmt)).scalar() or 0)
    is_peer_member = peer_member_count > 0

    deliberation_participation_stmt = select(func.count(EventDeliberationPeerOpinion.id)).where(
        EventDeliberationPeerOpinion.peer_user_id == user_id,
        EventDeliberationPeerOpinion.status == "SUBMITTED",
        EventDeliberationPeerOpinion.deleted_at.is_(None),
    )
    deliberation_participation_count = int((await session.execute(deliberation_participation_stmt)).scalar() or 0)

    # 경량숙의 검토(공간등록자)도 숙의 검토 활동으로 인정
    owner_review_stmt = select(EventDeliberation.approval_context).where(EventDeliberation.deleted_at.is_(None))
    owner_review_result = await session.execute(owner_review_stmt)
    owner_review_count = 0
    for (approval_context,) in owner_review_result.all():
        if not isinstance(approval_context, dict):
            continue
        light_adjustment = approval_context.get("light_adjustment")
        if not isinstance(light_adjustment, dict):
            continue
        owner_review = light_adjustment.get("owner_review")
        if not isinstance(owner_review, dict):
            continue
        reviewed_by = owner_review.get("reviewed_by")
        if str(reviewed_by).isdigit() and int(reviewed_by) == int(user_id):
            owner_review_count += 1

    deliberation_activity_count = deliberation_participation_count + owner_review_count

    outcome_counts = _count_outcome_categories(event_categories)

    def local_regular_evidence() -> tuple[bool, dict]:
        for space_id, event_ids in space_event_ids.items():
            if len(event_ids) >= 3:
                target_event_ids = sorted(event_ids, reverse=True)[:3]
                if all(event_id not in issue_event_ids for event_id in target_event_ids):
                    return True, {"space_id": space_id, "event_ids": target_event_ids, "issue_count": 0}
        return False, {"spaces_checked": len(space_event_ids)}

    checks: dict[str, tuple[bool, dict]] = {}
    checks["LOCAL_REGULAR"] = local_regular_evidence()
    checks["PERFECT_RECORD"] = (recent_no_issue, {"recent_event_ids": recent_event_ids, "issue_event_ids": list(issue_event_ids)})
    checks["QUICK_RESPONDER"] = (
        quick_responder,
        {"response_samples": [{"created_at": str(c), "read_at": str(r)} for c, r in fast_rows], "max_hours": 3},
    )
    checks["STEWARDSHIP"] = (
        is_peer_member and deliberation_activity_count >= 2,
        {
            "is_peer_member": is_peer_member,
            "deliberation_activity_count": deliberation_activity_count,
            "deliberation_participation_count": deliberation_participation_count,
            "deliberation_owner_review_count": owner_review_count,
        },
    )
    checks["COMMUNITY_BUILDER"] = (
        outcome_counts["community"] >= 2,
        {"count": outcome_counts["community"], "activity_event_count": len(all_activity_event_ids)},
    )
    checks["CULTURE_HOST"] = (
        outcome_counts["culture"] >= 2,
        {"count": outcome_counts["culture"], "activity_event_count": len(all_activity_event_ids)},
    )
    checks["KNOWLEDGE_SHARER"] = (
        outcome_counts["knowledge"] >= 2,
        {"count": outcome_counts["knowledge"], "activity_event_count": len(all_activity_event_ids)},
    )
    checks["LOCAL_ECONOMY_CATALYST"] = (
        outcome_counts["local_economy"] >= 2,
        {"count": outcome_counts["local_economy"], "activity_event_count": len(all_activity_event_ids)},
    )
    checks["CARE_NETWORKER"] = (
        outcome_counts["care"] >= 2,
        {"count": outcome_counts["care"], "activity_event_count": len(all_activity_event_ids)},
    )
    checks["GREEN_HOST"] = (
        outcome_counts["green"] >= 2,
        {"count": outcome_counts["green"], "activity_event_count": len(all_activity_event_ids)},
    )

    newly_awarded_codes: list[str] = []
    for code, (qualified, evidence) in checks.items():
        badge = badge_by_code.get(code)
        if badge is None:
            continue
        current = user_badge_by_badge_id.get(badge.id)
        if not qualified:
            continue
        if current is None:
            row = UserBadge(
                user_id=user_id,
                badge_id=badge.id,
                status="EARNED",
                source="AUTO",
                evidence=evidence,
                is_visible_on_profile=True,
                earned_at=now,
            )
            session.add(row)
            newly_awarded_codes.append(code)
            continue
        if current.status == "PENDING_ACCEPTANCE":
            current.status = "EARNED"
            current.evidence = evidence
            current.source = current.source or "AUTO"
            current.earned_at = current.earned_at or now
            current.is_visible_on_profile = True
            current.revoked_at = None
            newly_awarded_codes.append(code)
            continue
        if current.status != "EARNED":
            current.status = "EARNED"
            current.revoked_at = None
            current.earned_at = current.earned_at or now
            current.is_visible_on_profile = True
            current.source = current.source or "AUTO"
            current.evidence = evidence
            newly_awarded_codes.append(code)
            continue
        current.evidence = evidence

    await session.flush()
    return newly_awarded_codes


async def evaluate_award_and_notify_badges(
    session: AsyncSession,
    user_id: int,
    *,
    trigger: str,
    strict: bool = False,
) -> list[str]:
    """
    행동 완료 후 호출하는 공통 후처리 훅.
    - 배지 조건 재평가/부여
    - 신규 배지 획득 푸시 등록
    strict=False 이면 배지 처리 실패가 본 기능을 깨지 않도록 로그만 남깁니다.
    """
    try:
        newly_awarded_codes = await evaluate_and_award_badges(session, user_id)
        for code in newly_awarded_codes:
            await enqueue_push_notification(
                session,
                user_id=user_id,
                notification_type=PushNotificationType.BADGE_EARNED,
                category="badge_management",
                title=translate("notification.badge_earned.title"),
                body=translate("notification.badge_earned.body", badge_code=code),
                title_i18n=translations("notification.badge_earned.title"),
                body_i18n=translations("notification.badge_earned.body", badge_code=code),
                target_endpoint="/api/badges/me",
                target_method="GET",
                payload={"badge_code": code, "trigger": trigger},
                action_code="BADGE_EARNED",
            )
        return newly_awarded_codes
    except Exception:
        logger.exception("badge hook failed: user_id=%s trigger=%s", user_id, trigger)
        if strict:
            raise
        return []
