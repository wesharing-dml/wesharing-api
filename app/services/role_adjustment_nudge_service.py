from __future__ import annotations

import logging
from typing import Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event_participants import EventParticipant
from app.models.events import Event
from app.models.peer_group_join_requests import PeerGroupJoinRequest
from app.models.peer_group_members import PeerGroupMember
from app.models.peer_groups import PeerGroup
from app.models.push_notifications import PushNotification
from app.models.spaces import Space
from app.models.users import User
from app.schemas.notifications import PushNotificationType
from app.services.deep_link_service import peer_group_invite_link_pair
from app.schemas.users import UserStatus
from app.services.push_notification_service import enqueue_push_notification

logger = logging.getLogger(__name__)

PEER_INVITATION_REQUEST_TYPE = "INVITATION"

ROLE_NUDGE_CATEGORY = "peer_verification_request"
ROLE_NUDGE_PARTICIPANT_TO_PEER = "PARTICIPANT_TO_PEER"
ROLE_NUDGE_HOST_TO_PEER = "HOST_TO_PEER"
ROLE_NUDGE_OWNER_INVITE_PEERS = "OWNER_INVITE_PEERS"
ROLE_NUDGE_HOST_SPACE_DISCOVERY = "HOST_SPACE_DISCOVERY"

REPEATED_ACTIVITY_THRESHOLD = 2


def _space_owner_user_id(space: Space | None) -> int | None:
    if space is None:
        return None
    raw_owner_id = str(getattr(space, "owner_id", "") or "").strip()
    if raw_owner_id.startswith("u_"):
        raw_owner_id = raw_owner_id[2:]
    if not raw_owner_id.isdigit():
        return None
    return int(raw_owner_id)


async def _load_space(db: AsyncSession, space_id: int) -> Space | None:
    result = await db.execute(
        select(Space).where(
            Space.id == int(space_id),
            Space.deleted_at.is_(None),
        )
    )
    return result.scalar_one_or_none()


async def _load_primary_peer_group(db: AsyncSession, *, space_id: int, owner_user_id: int | None) -> PeerGroup | None:
    conditions = [
        PeerGroup.space_id == int(space_id),
        PeerGroup.status == "ACTIVE",
        PeerGroup.deleted_at.is_(None),
    ]
    if owner_user_id is not None:
        conditions.append(or_(PeerGroup.created_by_user_id == int(owner_user_id), PeerGroup.created_by_user_id.is_(None)))

    result = await db.execute(select(PeerGroup).where(*conditions).order_by(PeerGroup.id.asc()).limit(1))
    return result.scalar_one_or_none()


async def _active_user_ids(db: AsyncSession, user_ids: Iterable[int]) -> set[int]:
    normalized = sorted({int(user_id) for user_id in user_ids if int(user_id) > 0})
    if not normalized:
        return set()
    result = await db.execute(
        select(User.id).where(
            User.id.in_(normalized),
            User.deleted_at.is_(None),
            User.status == UserStatus.ACTIVE,
        )
    )
    return {int(user_id) for user_id in result.scalars().all()}


async def _active_member_user_ids(db: AsyncSession, *, peer_group_id: int) -> set[int]:
    result = await db.execute(
        select(PeerGroupMember.user_id).where(
            PeerGroupMember.peer_group_id == int(peer_group_id),
            PeerGroupMember.deleted_at.is_(None),
            PeerGroupMember.status == "ACTIVE",
        )
    )
    return {int(user_id) for user_id in result.scalars().all()}


async def _has_role_nudge_notification(
    db: AsyncSession,
    *,
    user_id: int,
    space_id: int,
    role_nudge_type: str,
) -> bool:
    result = await db.execute(
        select(PushNotification.id)
        .where(
            PushNotification.user_id == int(user_id),
            PushNotification.deleted_at.is_(None),
            PushNotification.payload["space_id"].astext == str(int(space_id)),
            PushNotification.payload["role_nudge_type"].astext == role_nudge_type,
        )
        .limit(1)
    )
    return result.first() is not None


async def _has_peer_group_invitation_or_membership(
    db: AsyncSession,
    *,
    peer_group_id: int,
    user_id: int,
) -> bool:
    member_result = await db.execute(
        select(PeerGroupMember.id)
        .where(
            PeerGroupMember.peer_group_id == int(peer_group_id),
            PeerGroupMember.user_id == int(user_id),
            PeerGroupMember.deleted_at.is_(None),
            PeerGroupMember.status == "ACTIVE",
        )
        .limit(1)
    )
    if member_result.first() is not None:
        return True

    request_result = await db.execute(
        select(PeerGroupJoinRequest.id)
        .where(
            PeerGroupJoinRequest.peer_group_id == int(peer_group_id),
            PeerGroupJoinRequest.user_id == int(user_id),
            PeerGroupJoinRequest.deleted_at.is_(None),
            PeerGroupJoinRequest.request_type == PEER_INVITATION_REQUEST_TYPE,
            PeerGroupJoinRequest.status.in_(["PENDING", "APPROVED"]),
        )
        .limit(1)
    )
    return request_result.first() is not None


async def _completed_participation_count(db: AsyncSession, *, space_id: int, user_id: int) -> int:
    result = await db.execute(
        select(func.count(func.distinct(Event.id)))
        .select_from(EventParticipant)
        .join(Event, Event.id == EventParticipant.event_id)
        .where(
            Event.space_id == int(space_id),
            Event.lifecycle_status == "EVENT_COMPLETED",
            Event.deleted_at.is_(None),
            EventParticipant.user_id == int(user_id),
            EventParticipant.deleted_at.is_(None),
            EventParticipant.application_status != "CANCELLED",
            Event.proposer_id != int(user_id),
        )
    )
    return int(result.scalar() or 0)


async def _completed_host_count(db: AsyncSession, *, space_id: int, user_id: int) -> int:
    result = await db.execute(
        select(func.count(Event.id)).where(
            Event.space_id == int(space_id),
            Event.proposer_id == int(user_id),
            Event.lifecycle_status == "EVENT_COMPLETED",
            Event.deleted_at.is_(None),
        )
    )
    return int(result.scalar() or 0)


async def _rule_gap_host_count(db: AsyncSession, *, space_id: int, user_id: int) -> int:
    result = await db.execute(
        select(func.count(Event.id)).where(
            Event.space_id == int(space_id),
            Event.proposer_id == int(user_id),
            Event.lifecycle_status == "EVENT_COMPLETED",
            Event.deleted_at.is_(None),
            or_(
                Event.mismatch_count >= 1,
                Event.proposal_check_status.in_(["LIGHT_DELIBERATION", "GENERAL_DELIBERATION"]),
                Event.status.in_(["light_deliberation_required", "need_deliberation", "deliberation_requested"]),
            ),
        )
    )
    return int(result.scalar() or 0)


async def _space_community_counts(db: AsyncSession, *, space_id: int, owner_user_id: int | None) -> tuple[int, int]:
    participant_conditions = [
        Event.space_id == int(space_id),
        Event.lifecycle_status == "EVENT_COMPLETED",
        Event.deleted_at.is_(None),
        EventParticipant.deleted_at.is_(None),
        EventParticipant.application_status != "CANCELLED",
    ]
    if owner_user_id is not None:
        participant_conditions.append(EventParticipant.user_id != int(owner_user_id))

    participant_result = await db.execute(
        select(func.count(func.distinct(EventParticipant.user_id)))
        .select_from(EventParticipant)
        .join(Event, Event.id == EventParticipant.event_id)
        .where(*participant_conditions)
    )
    event_result = await db.execute(
        select(func.count(Event.id)).where(
            Event.space_id == int(space_id),
            Event.lifecycle_status == "EVENT_COMPLETED",
            Event.deleted_at.is_(None),
        )
    )
    return int(participant_result.scalar() or 0), int(event_result.scalar() or 0)


async def _create_role_peer_invitation(
    db: AsyncSession,
    *,
    peer_group: PeerGroup,
    target_user_id: int,
    invited_by_user_id: int,
    space: Space,
    event: Event,
    role_nudge_type: str,
    trigger_count: int,
    body: str,
    trigger_reason: str,
) -> bool:
    if await _has_peer_group_invitation_or_membership(db, peer_group_id=int(peer_group.id), user_id=int(target_user_id)):
        return False
    if await _has_role_nudge_notification(db, user_id=int(target_user_id), space_id=int(space.id), role_nudge_type=role_nudge_type):
        return False

    invitation = PeerGroupJoinRequest(
        peer_group_id=int(peer_group.id),
        user_id=int(target_user_id),
        status="PENDING",
        request_type=PEER_INVITATION_REQUEST_TYPE,
        requested_role="MEMBER",
        invited_by_user_id=int(invited_by_user_id),
        note=f"역할 조정 넛지: {trigger_reason}",
    )
    db.add(invitation)
    await db.flush()
    links = peer_group_invite_link_pair(peer_group.id, invitation.id)

    await enqueue_push_notification(
        db,
        user_id=int(target_user_id),
        notification_type=PushNotificationType.SYSTEM_NOTICE,
        category=ROLE_NUDGE_CATEGORY,
        title="피어 그룹에 초대되었습니다",
        body=body,
        target_endpoint=f"/api/deliberations/peer-groups/{peer_group.id}/join-requests/{invitation.id}/me",
        target_method="GET",
        target_params={"peer_group_id": peer_group.id, "request_id": invitation.id},
        action_code="PEER_INVITE_ACCEPT_REQUIRED",
        payload={
            "role_nudge_type": role_nudge_type,
            "trigger_reason": trigger_reason,
            "trigger_count": trigger_count,
            "space_id": space.id,
            "space_name": space.name,
            "event_id": event.id,
            "peer_group_id": peer_group.id,
            "request_id": invitation.id,
            "request_type": PEER_INVITATION_REQUEST_TYPE,
            "status": "PENDING",
            "target_screen": "peer_group_invitation",
            "deep_link": links["deep_link"],
            "universal_link": links["universal_link"],
            "open_link": links["open_link"],
        },
    )
    return True


async def _enqueue_owner_peer_group_nudge(
    db: AsyncSession,
    *,
    owner_user_id: int,
    space: Space,
    event: Event,
    peer_group: PeerGroup | None,
    distinct_participant_count: int,
    completed_event_count: int,
) -> bool:
    if await _has_role_nudge_notification(
        db,
        user_id=int(owner_user_id),
        space_id=int(space.id),
        role_nudge_type=ROLE_NUDGE_OWNER_INVITE_PEERS,
    ):
        return False

    target_endpoint = "/api/deliberations/peer-groups"
    target_params: dict[str, int | bool] = {"space_id": int(space.id), "my_created_only": True}
    if peer_group is not None:
        target_params["peer_group_id"] = int(peer_group.id)

    await enqueue_push_notification(
        db,
        user_id=int(owner_user_id),
        notification_type=PushNotificationType.SYSTEM_NOTICE,
        category=ROLE_NUDGE_CATEGORY,
        title="피어 그룹에 초대해보세요",
        body=f"{space.name} 공간에 참여자가 늘고 있어요. 함께 운영할 피어 그룹을 만들어보세요.",
        target_endpoint=target_endpoint,
        target_method="GET",
        target_params=target_params,
        action_code="PEER_GROUP_MEMBER_INVITE_NUDGE",
        payload={
            "role_nudge_type": ROLE_NUDGE_OWNER_INVITE_PEERS,
            "trigger_reason": "공간 반복 이용/참여 데이터가 누적되어 공동 운영 후보 초대가 필요합니다.",
            "trigger_count": max(distinct_participant_count, completed_event_count),
            "distinct_participant_count": distinct_participant_count,
            "completed_event_count": completed_event_count,
            "space_id": space.id,
            "space_name": space.name,
            "event_id": event.id,
            "peer_group_id": peer_group.id if peer_group else None,
            "target_screen": "peer_group_member_manage" if peer_group else "peer_group_create",
        },
    )
    return True


async def _enqueue_host_space_discovery_nudge(
    db: AsyncSession,
    *,
    user_id: int,
    space: Space,
    event: Event,
    trigger_count: int,
) -> bool:
    if await _has_role_nudge_notification(
        db,
        user_id=int(user_id),
        space_id=int(space.id),
        role_nudge_type=ROLE_NUDGE_HOST_SPACE_DISCOVERY,
    ):
        return False

    await enqueue_push_notification(
        db,
        user_id=int(user_id),
        notification_type=PushNotificationType.SYSTEM_NOTICE,
        category="trust_asset_update",
        title="새로운 역할이 열렸어요",
        body=f"{space.name}에서의 운영 경험을 바탕으로 새로운 공간을 발견하고 연결해보세요.",
        target_endpoint="/api/spaces",
        target_method="GET",
        target_params={"source": "role_nudge", "space_id": int(space.id)},
        action_code="ROLE_SPACE_DISCOVERY_NUDGE",
        payload={
            "role_nudge_type": ROLE_NUDGE_HOST_SPACE_DISCOVERY,
            "trigger_reason": "기존 규칙으로 바로 처리되지 않은 이벤트 운영 경험이 반복되었습니다.",
            "trigger_count": trigger_count,
            "space_id": space.id,
            "space_name": space.name,
            "event_id": event.id,
            "target_screen": "space_discovery_registration",
        },
    )
    return True


async def evaluate_role_adjustment_nudges_for_event(db: AsyncSession, event: Event) -> dict[str, int]:
    """
    정책 2.0 역할 조정 넛지를 이벤트 완료 시점의 행동 데이터 기준으로 평가한다.

    문서의 정성 조건 중 현재 DB로 판별 가능한 기준을 우선 적용한다.
    - 동일 공간 반복 참여 2회 이상: 참여자 -> 피어그룹 초대
    - 동일 공간 반복 운영 2회 이상: 제안자/호스트 -> 피어그룹 초대
    - 공간 반복 이용/참여 누적: 공간 등록자 -> 피어그룹 멤버 초대 관리 넛지
    - 규칙 불일치/숙의 필요 이벤트 반복: 호스트 -> 공간 발굴/연결 넛지
    """
    if event is None or not getattr(event, "space_id", None):
        return {"checked": 0, "created": 0, "skipped": 1}

    space = await _load_space(db, int(event.space_id))
    if space is None:
        return {"checked": 0, "created": 0, "skipped": 1}

    owner_user_id = _space_owner_user_id(space)
    peer_group = await _load_primary_peer_group(db, space_id=int(space.id), owner_user_id=owner_user_id)
    invited_by_user_id: int | None = None
    if peer_group is not None:
        invited_by_user_id = owner_user_id or (int(peer_group.created_by_user_id) if peer_group.created_by_user_id else None)

    participant_result = await db.execute(
        select(EventParticipant.user_id).where(
            EventParticipant.event_id == int(event.id),
            EventParticipant.deleted_at.is_(None),
            EventParticipant.application_status != "CANCELLED",
        )
    )
    participant_user_ids = {int(user_id) for user_id in participant_result.scalars().all()}
    if event.proposer_id:
        participant_user_ids.discard(int(event.proposer_id))
    if owner_user_id is not None:
        participant_user_ids.discard(int(owner_user_id))

    checked = 0
    created = 0
    skipped = 0

    active_participant_ids = await _active_user_ids(db, participant_user_ids)
    if peer_group is not None and invited_by_user_id is not None:
        for participant_user_id in sorted(active_participant_ids):
            checked += 1
            count = await _completed_participation_count(db, space_id=int(space.id), user_id=participant_user_id)
            if count < REPEATED_ACTIVITY_THRESHOLD:
                skipped += 1
                continue
            body = f"{space.name}에서의 반복된 활동을 바탕으로 피어 그룹에 참여해보세요."
            did_create = await _create_role_peer_invitation(
                db,
                peer_group=peer_group,
                target_user_id=participant_user_id,
                invited_by_user_id=int(invited_by_user_id),
                space=space,
                event=event,
                role_nudge_type=ROLE_NUDGE_PARTICIPANT_TO_PEER,
                trigger_count=count,
                body=body,
                trigger_reason=f"동일 공간 참여 완료 {count}회",
            )
            created += 1 if did_create else 0
            skipped += 0 if did_create else 1
    else:
        skipped += len(active_participant_ids)

    proposer_user_id = int(event.proposer_id) if event.proposer_id else None
    if proposer_user_id is not None and proposer_user_id != owner_user_id:
        active_host_ids = await _active_user_ids(db, [proposer_user_id])
        if proposer_user_id in active_host_ids:
            host_count = await _completed_host_count(db, space_id=int(space.id), user_id=proposer_user_id)
            checked += 1
            if peer_group is not None and invited_by_user_id is not None and host_count >= REPEATED_ACTIVITY_THRESHOLD:
                did_create = await _create_role_peer_invitation(
                    db,
                    peer_group=peer_group,
                    target_user_id=proposer_user_id,
                    invited_by_user_id=int(invited_by_user_id),
                    space=space,
                    event=event,
                    role_nudge_type=ROLE_NUDGE_HOST_TO_PEER,
                    trigger_count=host_count,
                    body=f"{space.name}에서의 운영 경험을 바탕으로 피어 그룹에 참여해보세요.",
                    trigger_reason=f"동일 공간 이벤트 운영 완료 {host_count}회",
                )
                created += 1 if did_create else 0
                skipped += 0 if did_create else 1
            else:
                skipped += 1

            rule_gap_count = await _rule_gap_host_count(db, space_id=int(space.id), user_id=proposer_user_id)
            checked += 1
            if rule_gap_count >= REPEATED_ACTIVITY_THRESHOLD:
                did_create = await _enqueue_host_space_discovery_nudge(
                    db,
                    user_id=proposer_user_id,
                    space=space,
                    event=event,
                    trigger_count=rule_gap_count,
                )
                created += 1 if did_create else 0
                skipped += 0 if did_create else 1
            else:
                skipped += 1

    if owner_user_id is not None:
        active_owner_ids = await _active_user_ids(db, [owner_user_id])
        if owner_user_id in active_owner_ids:
            distinct_participant_count, completed_event_count = await _space_community_counts(
                db,
                space_id=int(space.id),
                owner_user_id=owner_user_id,
            )
            checked += 1
            active_member_count = len(await _active_member_user_ids(db, peer_group_id=int(peer_group.id))) if peer_group else 0
            should_nudge_owner = (
                max(distinct_participant_count, completed_event_count) >= REPEATED_ACTIVITY_THRESHOLD
                and active_member_count <= 1
            )
            if should_nudge_owner:
                did_create = await _enqueue_owner_peer_group_nudge(
                    db,
                    owner_user_id=owner_user_id,
                    space=space,
                    event=event,
                    peer_group=peer_group,
                    distinct_participant_count=distinct_participant_count,
                    completed_event_count=completed_event_count,
                )
                created += 1 if did_create else 0
                skipped += 0 if did_create else 1
            else:
                skipped += 1

    logger.info(
        "Role adjustment nudges evaluated: event_id=%s space_id=%s checked=%s created=%s skipped=%s",
        event.id,
        space.id,
        checked,
        created,
        skipped,
    )
    return {"checked": checked, "created": created, "skipped": skipped}
