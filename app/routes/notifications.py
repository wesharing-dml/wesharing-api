from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import or_, select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import insert

from app.config.db import get_async_db
from app.models.events import Event
from app.models.push_notifications import PushNotification
from app.models.user_push_tokens import UserPushToken
from app.models.users import User
from app.i18n.messages import normalize_locale, notification_translations_for_action
from app.routes.users import get_user_from_token
from app.schemas.notifications import (
    PushNotificationCategoryCount,
    PushNotificationDeleteResponse,
    PushNotificationDestinationCount,
    PushNotificationListResponse,
    PushNotificationReadAllResponse,
    PushNotificationReadResponse,
    PushNotificationResponse,
    PushPlatform,
    PushNotificationType,
    PushTokenRegisterRequest,
    TrustOverviewResponse,
    PushTokenResponse,
)
from app.services.badge_policy_service import evaluate_award_and_notify_badges
from app.services.push_notification_service import push_click_landing

router = APIRouter(prefix="/notifications")

NOTIFICATION_CATEGORY_VALUES = [
    "normal",
    "badge_management",
    "payment_booking",
    "event_reminder",
    "trust_asset_update",
    "evidence_package_submission",
    "proof_submission",
    "peer_verification_request",
    "issue_rule_adjustment",
    "trust_task",
]

NOTIFICATION_CATEGORY_DESCRIPTION = (
    "알림 카테고리 필터(옵션).\n"
    "- normal: 일반 시스템/상태 알림\n"
    "- badge_management: 배지 획득/관리 알림. 배지 수락 플로우는 deprecated 되었습니다.\n"
    "- payment_booking: 결제/예약/이용권 알림\n"
    "- event_reminder: 체크인/리뷰/일정 리마인더\n"
    "- trust_asset_update: 신뢰 등급/활동 기록/자산 반환 알림\n"
    "- evidence_package_submission: 증빙/증거 패키지 제출 흐름 알림\n"
    "- proof_submission: 활동 증빙 제출/보완 요청 알림\n"
    "- peer_verification_request: 피어 확인/보증 요청 흐름 알림\n"
    "- issue_rule_adjustment: 이슈/규칙 조정 흐름 알림\n"
    "- trust_task: Trust 화면에서 처리해야 하는 일반 작업 알림\n"
    "미입력 시 전체 카테고리를 조회합니다."
)

NOTIFICATION_ACTION_CODE_VALUES = [
    "PROPOSER_OPTION_SELECTION_REQUIRED",
    "LIGHT_REVIEW_REQUIRED",
    "LIGHT_REVIEW_APPROVED",
    "LIGHT_REVIEW_REWORK_REQUIRED",
    "PEER_EVIDENCE_REVIEW_REQUEST",
    "PEER_SUPPORT_REQUEST",
    "PROPOSER_EVIDENCE_REVIEW_RESULT",
    "PEER_EVIDENCE_PACKAGE_SUBMITTED",
    "EVENT_AUTO_APPROVED",
    "EVENT_PAYMENT_COMPLETED",
    "SPACE_USAGE_COMPLETED_REVIEW_READY",
    "PARTICIPANT_CHECKED_OUT",
    "CHECKOUT_EVIDENCE_REQUIRED",
    "EVENT_REVIEW_REQUIRED",
    "EVENT_COMPLETED",
    "EVENT_HOST_SUMMARY_READY",
    "EVENT_HOST_REVIEW_SUMMARY_READY",
    "EVENT_CANCELLED",
    "EVENT_SPACE_USAGE_REJECTED",
    "EVENT_PARTICIPATION_CANCELLED",
    "EVENT_ENTRY_NOTICE",
    "BADGE_EARNED",
    "BADGE_ACCEPT_REQUIRED",
    "PEER_INVITE_ACCEPT_REQUIRED",
    "PEER_GROUP_APPLICATION_AVAILABLE",
    "PEER_GROUP_MEMBER_INVITE_NUDGE",
    "ROLE_SPACE_DISCOVERY_NUDGE",
    "PROOF_SUBMISSION_REQUIRED",
    "PROOF_SUPPLEMENT_REQUIRED",
    "CHECKOUT_REMINDER",
    "EVENT_CHECKIN_HOST",
    "EVENT_CHECKIN_REQUIRED",
    "ISSUE_ACTION_REQUIRED",
    "ISSUE_STATUS_UPDATED",
    "ISSUE_RESOLVED",
    "ISSUE_UNRESOLVABLE",
    "FEEDBACK_RECEIVED",
    "PARTICIPANT_EVALUATION_RECEIVED",
    "RULE_VOTE_REQUIRED",
    "RULE_CHANGE_PROPOSAL_CREATED",
    "PAYMENT_EXPIRING_SOON",
    "CHECKIN_REMINDER",
    "TRUST_LEVEL_UPDATED",
    "TRUST_RECORD_UPDATED",
    "SPACE_VERIFICATION_REQUIRED",
    "SPACE_VERIFICATION_APPROVED",
    "SPACE_VERIFICATION_FAILED",
    "SPACE_USAGE_COMPLETION_SUPPLEMENT_REQUIRED",
    "SPACE_USAGE_COMPLETION_ADDITIONAL_REVIEW_REQUIRED",
    "SPACE_USAGE_COMPLETION_SUPPLEMENT_SUBMITTED",
    "TALENT_VERIFICATION_APPROVED",
    "TALENT_VERIFICATION_FAILED",
]

PROFILE_NOTIFICATION_CATEGORIES = {
    "normal",
    "badge_management",
    "payment_booking",
    "event_reminder",
    "trust_asset_update",
}

TRUST_NOTIFICATION_CATEGORIES = {
    "evidence_package_submission",
    "proof_submission",
    "peer_verification_request",
    "issue_rule_adjustment",
    "trust_task",
}

TRUST_ACTION_CODES = {
    "PROPOSER_OPTION_SELECTION_REQUIRED",
    "LIGHT_REVIEW_REQUIRED",
    "LIGHT_REVIEW_REWORK_REQUIRED",
    "PEER_EVIDENCE_REVIEW_REQUEST",
    "PEER_SUPPORT_REQUEST",
    "PROPOSER_EVIDENCE_REVIEW_RESULT",
    "PEER_EVIDENCE_PACKAGE_SUBMITTED",
    "CHECKOUT_EVIDENCE_REQUIRED",
    "SPACE_USAGE_COMPLETION_SUPPLEMENT_REQUIRED",
    "SPACE_USAGE_COMPLETION_ADDITIONAL_REVIEW_REQUIRED",
    "SPACE_USAGE_COMPLETION_SUPPLEMENT_SUBMITTED",
    "PROOF_SUBMISSION_REQUIRED",
    "PROOF_SUPPLEMENT_REQUIRED",
    "CHECKOUT_REMINDER",
    "ISSUE_ACTION_REQUIRED",
    "ISSUE_STATUS_UPDATED",
    "ISSUE_RESOLVED",
    "ISSUE_UNRESOLVABLE",
    "RULE_VOTE_REQUIRED",
    "RULE_CHANGE_PROPOSAL_CREATED",
    "PEER_GROUP_MEMBER_INVITE_NUDGE",
    "SPACE_VERIFICATION_REQUIRED",
}


def _notification_destination(notification: PushNotification) -> str:
    action_code = notification.action_code
    if action_code == "LIGHT_REVIEW_APPROVED":
        return "profile"
    if action_code in TRUST_ACTION_CODES or notification.category in TRUST_NOTIFICATION_CATEGORIES:
        return "trust"
    return "profile"


def _event_id_from_notification(notification: PushNotification) -> int | None:
    for source in (notification.payload, notification.target_params):
        if not isinstance(source, dict):
            continue
        raw = source.get("event_id")
        try:
            return int(raw)
        except (TypeError, ValueError):
            continue
    return None


def _is_event_completed_review_notification(notification: PushNotification) -> bool:
    payload = notification.payload if isinstance(notification.payload, dict) else {}
    action_code = notification.action_code
    if action_code == "SPACE_USAGE_COMPLETED_REVIEW_READY":
        return notification.notification_type == PushNotificationType.EVENT_STATUS_CHANGED
    return (
        notification.notification_type == PushNotificationType.EVENT_STATUS_CHANGED
        and action_code in {"EVENT_REVIEW_REQUIRED", "EVENT_COMPLETED", "EVENT_HOST_REVIEW_SUMMARY_READY"}
        and payload.get("lifecycle_status") == "EVENT_COMPLETED"
    )


def _notification_response(
    notification: PushNotification,
    *,
    event_proposer_by_id: dict[int, int] | None = None,
    locale: str | None = None,
) -> PushNotificationResponse:
    response = PushNotificationResponse.model_validate(notification)
    for key, value in push_click_landing().items():
        setattr(response, key, value)
    display_at = (
        response.created_at
        or getattr(notification, "created_at", None)
        or getattr(notification, "updated_at", None)
        or response.sent_at
        or response.scheduled_at
        or response.read_at
    )
    response.created_at = response.created_at or display_at
    response.display_at = display_at
    response.display_date = display_at.date().isoformat() if display_at else None
    payload = response.payload if isinstance(response.payload, dict) else {}
    response.title_i18n = payload.get("title_i18n") if isinstance(payload.get("title_i18n"), dict) else None
    response.body_i18n = payload.get("body_i18n") if isinstance(payload.get("body_i18n"), dict) else None
    if response.title_i18n is None or response.body_i18n is None:
        inferred_title_i18n, inferred_body_i18n = notification_translations_for_action(
            action_code=response.action_code or payload.get("action_code"),
            title=response.title,
            body=response.body,
            payload=payload,
            target_params=response.target_params,
        )
        response.title_i18n = response.title_i18n or inferred_title_i18n
        response.body_i18n = response.body_i18n or inferred_body_i18n
    selected_locale = normalize_locale(locale)
    if response.title_i18n and response.title_i18n.get(selected_locale):
        response.title = response.title_i18n[selected_locale]
    if response.body_i18n and response.body_i18n.get(selected_locale):
        response.body = response.body_i18n[selected_locale]
    response.action_completed = bool(payload.get("action_completed") is True or str(payload.get("action_completed")).lower() == "true")
    response.completed_action_code = str(payload.get("completed_action_code") or "").strip() or None
    response.action_completed_at = str(payload.get("action_completed_at") or "").strip() or None
    if response.action_code in {"ISSUE_STATUS_UPDATED", "ISSUE_RESOLVED", "ISSUE_UNRESOLVABLE"}:
        response.payload = dict(response.payload or {})
        response.target_params = dict(response.target_params or {})
        response.target_params.setdefault(
            "view_mode",
            "evaluation" if response.action_code in {"ISSUE_RESOLVED", "ISSUE_UNRESOLVABLE"} else "detail",
        )
        event_id = response.target_params.get("event_id") or response.payload.get("event_id")
        issue_id = response.target_params.get("issue_id") or response.payload.get("issue_id")
        if event_id is not None and issue_id is not None:
            response.payload.setdefault("detail_endpoint", f"/api/events/{event_id}/runtime/issues/{issue_id}")
            if response.action_code in {"ISSUE_RESOLVED", "ISSUE_UNRESOLVABLE"}:
                response.payload.setdefault("evaluation_endpoint", f"/api/events/{event_id}/runtime/issues/{issue_id}/evaluation")
    if not _is_event_completed_review_notification(notification):
        return response

    event_id = _event_id_from_notification(notification)
    proposer_id = event_proposer_by_id.get(event_id) if event_proposer_by_id and event_id is not None else None
    if proposer_id is None:
        payload = response.payload if isinstance(response.payload, dict) else {}
        target_params = response.target_params if isinstance(response.target_params, dict) else {}
        raw_proposer_id = payload.get("proposer_id") or target_params.get("proposer_id")
        try:
            proposer_id = int(raw_proposer_id)
        except (TypeError, ValueError):
            proposer_id = None
    if proposer_id is None:
        return response

    response.payload = dict(response.payload or {})
    response.payload["proposer_id"] = proposer_id
    response.target_params = dict(response.target_params or {})
    response.target_params["proposer_id"] = proposer_id
    if response.action_code == "SPACE_USAGE_COMPLETED_REVIEW_READY" and event_id is not None:
        response.target_endpoint = f"/api/events/{event_id}/completion-review"
        response.target_method = "GET"
        response.payload["completion_review_endpoint"] = f"/api/events/{event_id}/completion-review"
        response.payload.setdefault("review_summary_endpoint", f"/api/events/{event_id}/review-summary")
    return response


async def _event_proposer_map_for_notifications(
    db: AsyncSession,
    notifications: list[PushNotification],
) -> dict[int, int]:
    event_ids = {
        event_id
        for notification in notifications
        if _is_event_completed_review_notification(notification)
        for event_id in [_event_id_from_notification(notification)]
        if event_id is not None
    }
    if not event_ids:
        return {}

    result = await db.execute(select(Event.id, Event.proposer_id).where(Event.id.in_(event_ids)))
    return {int(event_id): int(proposer_id) for event_id, proposer_id in result.all() if proposer_id is not None}


def _is_push_token_user_fk_error(exc: IntegrityError) -> bool:
    """Match structured driver diagnostics; never inspect/log SQL parameters."""
    cause = exc.orig
    seen = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        sqlstate = getattr(cause, "sqlstate", None) or getattr(cause, "pgcode", None)
        constraint = getattr(cause, "constraint_name", None) or getattr(getattr(cause, "diag", None), "constraint_name", None)
        if sqlstate == "23503" and constraint == "user_push_tokens_user_id_fkey":
            return True
        cause = getattr(cause, "__cause__", None)
    return False


@router.post(
    "/push-token",
    response_model=PushTokenResponse,
    openapi_extra={"summary": "FCM 디바이스 토큰 등록", "x-summary-kr": "FCM 디바이스 토큰 등록"},
)
async def register_push_token(
    request: PushTokenRegisterRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """
    사용자의 FCM 디바이스 토큰을 등록하거나 갱신합니다.
    아직 FCM 키가 없어도 토큰은 미리 저장할 수 있으며, 이후 FCM 설정 완료 시 전송에 사용할 수 있습니다.
    """
    user_id = user_data.get("user_id")
    if type(user_id) is not int or user_id <= 0:
        raise HTTPException(status_code=401, detail={"code": "INVALID_TOKEN", "content": "Invalid token"})
    # Use the same DB/transaction as registration. FOR SHARE also blocks a
    # concurrent soft delete until the registration transaction finishes.
    existing_user_id = (await db.execute(
        select(User.id).where(User.id == user_id, User.deleted_at.is_(None)).with_for_update(read=True)
    )).scalar_one_or_none()
    if existing_user_id is None:
        raise HTTPException(status_code=401, detail={"code": "INVALID_TOKEN", "content": "Invalid token"})
    now = datetime.utcnow()
    values = {
        "user_id": user_id,
        "fcm_token": request.fcm_token,
        "platform": request.platform.value if isinstance(request.platform, PushPlatform) else str(request.platform),
        "device_id": request.device_id,
        "app_version": request.app_version,
        "device_metadata": request.device_metadata,
        "is_active": True,
        "last_seen_at": now,
        "deleted_at": None,
    }
    # The token is globally unique, including soft-deleted registrations. Let
    # PostgreSQL serialize concurrent registrations instead of SELECT then INSERT.
    stmt = insert(UserPushToken).values(**values).on_conflict_do_update(
        index_elements=[UserPushToken.fcm_token],
        set_={**{key: value for key, value in values.items() if key != "fcm_token"}, "updated_at": now},
    ).returning(UserPushToken)
    try:
        token_row = (await db.execute(stmt)).scalar_one()
        await db.flush()
        # Load the response while the user lock is held; do not query a token
        # after commit when a concurrent user deletion may cascade it away.
        await db.refresh(token_row)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if _is_push_token_user_fk_error(exc):
            raise HTTPException(status_code=401, detail={"code": "INVALID_TOKEN", "content": "Invalid token"}) from None
        raise
    return token_row


@router.get(
    "/me",
    response_model=PushNotificationListResponse,
    description=(
        "로그인한 사용자의 푸시 알림 목록을 최신순으로 조회합니다.\n"
        "category query로 카테고리별 필터링이 가능합니다.\n"
        "is_read=false를 전달하면 안 읽은 알림만 조회하며, total_count로 미읽음 여부를 판단할 수 있습니다.\n"
        "action_code는 FE 화면 라우팅용 명시 필드입니다."
    ),
    openapi_extra={
        "summary": "내 푸시 알림 목록 조회",
        "x-summary-kr": "내 푸시 알림 목록 조회",
        "x-category-values": NOTIFICATION_CATEGORY_VALUES,
        "x-action-code-values": NOTIFICATION_ACTION_CODE_VALUES,
    },
)
async def list_my_push_notifications(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    category: str | None = Query(
        None,
        description=NOTIFICATION_CATEGORY_DESCRIPTION,
        json_schema_extra={"enum": NOTIFICATION_CATEGORY_VALUES},
    ),
    is_read: bool | None = Query(
        None,
        description="읽음 여부 필터. false=안 읽은 알림만, true=읽은 알림만, 미전달=전체",
    ),
    locale: str | None = Query(None, description="표시 언어 locale. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """로그인한 사용자의 푸시 알림 목록을 최신순으로 조회합니다."""
    user_id = user_data["user_id"]

    base_conditions = [
        PushNotification.user_id == user_id,
        PushNotification.deleted_at.is_(None),
        or_(
            PushNotification.scheduled_at.is_(None),
            PushNotification.scheduled_at <= datetime.utcnow(),
            (PushNotification.payload["action_code"].astext == "EVENT_CANCELLED")
            & (PushNotification.send_attempt_count > 0),
        ),
    ]
    if category:
        base_conditions.append(PushNotification.category == category)
    if is_read is not None:
        base_conditions.append(PushNotification.is_read.is_(is_read))

    total_stmt = select(func.count()).select_from(PushNotification).where(*base_conditions)
    total_result = await db.execute(total_stmt)
    total_count = int(total_result.scalar() or 0)

    stmt = (
        select(PushNotification)
        .where(*base_conditions)
        .order_by(PushNotification.created_at.desc(), PushNotification.id.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(stmt)
    notifications = list(result.scalars().all())
    event_proposer_by_id = await _event_proposer_map_for_notifications(db, notifications)
    response_locale = normalize_locale(locale or accept_language)
    items = [
        _notification_response(item, event_proposer_by_id=event_proposer_by_id, locale=response_locale)
        for item in notifications
    ]
    return PushNotificationListResponse(items=items, total_count=total_count, limit=limit, offset=offset)


@router.patch(
    "/{notification_id}/read",
    response_model=PushNotificationReadResponse,
    openapi_extra={
        "summary": "푸시 알림 읽음 처리",
        "x-summary-kr": "푸시 알림 읽음 처리",
        "x-client-scope": "FE",
        "x-screen-id": "Trust/알림카드 상세 진입",
    },
)
async def mark_push_notification_as_read(
    notification_id: int,
    locale: str | None = Query(None, description="표시 언어 locale. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """내 푸시 알림 1건을 읽음 처리합니다."""
    user_id = user_data["user_id"]
    stmt = select(PushNotification).where(
        PushNotification.id == notification_id,
        PushNotification.user_id == user_id,
        PushNotification.deleted_at.is_(None),
    )
    result = await db.execute(stmt)
    notification = result.scalar_one_or_none()
    if not notification:
        raise HTTPException(status_code=404, detail={"code": "NOTIFICATION_NOT_FOUND", "content": "알림을 찾을 수 없습니다."})

    notification.is_read = True
    if notification.read_at is None:
        notification.read_at = datetime.utcnow()

    await db.flush()
    await evaluate_award_and_notify_badges(db, user_id, trigger="notification_read")
    await db.commit()
    await db.refresh(notification)
    event_proposer_by_id = await _event_proposer_map_for_notifications(db, [notification])
    return PushNotificationReadResponse(
        item=_notification_response(
            notification,
            event_proposer_by_id=event_proposer_by_id,
            locale=normalize_locale(locale or accept_language),
        )
    )


@router.patch(
    "/read-all",
    response_model=PushNotificationReadAllResponse,
    description="[Trust 알림함] '모두 읽음' 버튼 처리. 내 미읽음 알림을 일괄 읽음 처리합니다.",
    openapi_extra={
        "summary": "푸시 알림 전체 읽음 처리",
        "x-summary-kr": "푸시 알림 전체 읽음 처리",
        "x-client-scope": "FE",
        "x-screen-id": "Trust/알림함 (모두 읽음)",
    },
)
async def mark_all_push_notifications_as_read(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = user_data["user_id"]
    stmt = select(PushNotification).where(
        PushNotification.user_id == user_id,
        PushNotification.deleted_at.is_(None),
        PushNotification.is_read.is_(False),
    )
    result = await db.execute(stmt)
    rows = result.scalars().all()

    now = datetime.utcnow()
    for row in rows:
        row.is_read = True
        if row.read_at is None:
            row.read_at = now

    updated_count = len(rows)
    await db.flush()
    await evaluate_award_and_notify_badges(db, user_id, trigger="notification_read")
    await db.commit()
    return PushNotificationReadAllResponse(updated_count=updated_count)


@router.delete(
    "/{notification_id}",
    response_model=PushNotificationDeleteResponse,
    description="[Trust 알림함] 알림 카드 우측 X 버튼(개별 삭제). Soft delete 처리합니다.",
    openapi_extra={
        "summary": "푸시 알림 개별 삭제",
        "x-summary-kr": "푸시 알림 개별 삭제",
        "x-client-scope": "FE",
        "x-screen-id": "Trust/알림함 (카드 X 삭제)",
    },
)
async def delete_my_push_notification(
    notification_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = user_data["user_id"]
    stmt = select(PushNotification).where(
        PushNotification.id == notification_id,
        PushNotification.user_id == user_id,
        PushNotification.deleted_at.is_(None),
    )
    result = await db.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "NOTIFICATION_NOT_FOUND", "content": "알림을 찾을 수 없습니다."})

    row.deleted_at = datetime.utcnow()
    await db.commit()
    return PushNotificationDeleteResponse(notification_id=notification_id)


@router.get(
    "/trust/overview",
    response_model=TrustOverviewResponse,
    description=(
        "[Trust 메인] 알림/카테고리 뱃지 표시용 통합 조회.\n"
        "알림함 리스트 진입 전에 메인 카드에서 숫자 뱃지를 표시할 때 사용합니다."
    ),
    openapi_extra={
        "summary": "Trust 메인 통합 요약 조회",
        "x-summary-kr": "Trust 메인 통합 요약 조회",
        "x-client-scope": "FE",
        "x-screen-id": "Trust 메인",
    },
)
async def get_trust_overview(
    recent_limit: int = Query(3, ge=1, le=10, description="최근 알림 미리보기 개수"),
    locale: str | None = Query(None, description="표시 언어 locale. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = user_data["user_id"]
    base_conditions = [
        PushNotification.user_id == user_id,
        PushNotification.deleted_at.is_(None),
        or_(
            PushNotification.scheduled_at.is_(None),
            PushNotification.scheduled_at <= datetime.utcnow(),
            (PushNotification.payload["action_code"].astext == "EVENT_CANCELLED")
            & (PushNotification.send_attempt_count > 0),
        ),
    ]

    # Trust 홈은 앱 시작/탭 전환 때 자주 호출된다. 기존 구현은 카테고리마다
    # count 쿼리를 두 번씩 추가해 한 번의 화면 진입에 다수의 DB 왕복이 발생했다.
    # 같은 알림 목록을 한 번만 읽고 전체/카테고리/목적지 카운트를 함께 계산한다.
    all_stmt = (
        select(PushNotification)
        .where(*base_conditions)
        .order_by(PushNotification.created_at.desc(), PushNotification.id.desc())
    )
    all_notifications = list((await db.execute(all_stmt)).scalars().all())
    unread_total_count = sum(1 for row in all_notifications if not row.is_read)
    destination_counts: list[PushNotificationDestinationCount] = []
    for destination in ("profile", "trust"):
        destination_rows = [row for row in all_notifications if _notification_destination(row) == destination]
        destination_counts.append(
            PushNotificationDestinationCount(
                destination=destination,
                unread_count=sum(1 for row in destination_rows if not row.is_read),
                total_count=len(destination_rows),
            )
        )

    category_counts: list[PushNotificationCategoryCount] = []
    for category in NOTIFICATION_CATEGORY_VALUES:
        category_rows = [row for row in all_notifications if row.category == category]
        total_count = len(category_rows)
        unread_count = sum(1 for row in category_rows if not row.is_read)
        category_counts.append(
            PushNotificationCategoryCount(
                category=category,
                unread_count=unread_count,
                total_count=total_count,
            )
        )

    recent_notifications = all_notifications[:recent_limit]
    event_proposer_by_id = await _event_proposer_map_for_notifications(db, recent_notifications)
    response_locale = normalize_locale(locale or accept_language)
    recent_items = [
        _notification_response(item, event_proposer_by_id=event_proposer_by_id, locale=response_locale)
        for item in recent_notifications
    ]

    return TrustOverviewResponse(
        unread_total_count=unread_total_count,
        profile_unread_count=next((item.unread_count for item in destination_counts if item.destination == "profile"), 0),
        trust_unread_count=next((item.unread_count for item in destination_counts if item.destination == "trust"), 0),
        category_counts=category_counts,
        destination_counts=destination_counts,
        recent_items=recent_items,
    )
