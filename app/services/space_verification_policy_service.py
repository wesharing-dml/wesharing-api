from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.space_verifications import SpaceVerificationRequest, SpaceVerificationReview
from app.models.spaces import Space
from app.models.users import User
from app.schemas.notifications import PushNotificationType
from app.schemas.tokens import TokenSource, TokenType
from app.schemas.users import UserStatus
from app.services.deep_link_service import space_verification_link_pair
from app.services.badge_policy_service import award_verification_completed_badge
from app.services.push_notification_service import enqueue_push_notification
from app.services.token_service import create_token


SPACE_VERIFICATION_REQUIRED_ACTION = "SPACE_VERIFICATION_REQUIRED"
SPACE_VERIFICATION_FAILED_ACTION = "SPACE_VERIFICATION_FAILED"
SPACE_VERIFICATION_APPROVED_ACTION = "SPACE_VERIFICATION_APPROVED"
SPACE_VERIFICATION_EXPIRES_HOURS = 24
SPACE_VERIFICATION_FAILURE_LABELS = {
    "address_match": "첨부 서류의 주소가 등록한 공간 주소와 일치하지 않습니다.",
    "date_valid": "첨부 서류의 발급일 또는 유효기간이 검증 기준을 충족하지 않습니다.",
    "document_type_recognized": "지원하는 서류 유형을 확인할 수 없습니다.",
    "required_fields_present": "검증에 필요한 서류 정보가 부족합니다.",
    "field_confidence": "서류 인식 신뢰도가 기준보다 낮습니다.",
    "GOOGLE_VISION_API_KEY_REQUIRED": "이미지 OCR 설정이 완료되지 않았습니다.",
    "PDF_TEXT_NOT_EXTRACTABLE_DOCUMENT_OCR_REQUIRED": "PDF에서 텍스트를 추출할 수 없어 OCR 처리가 필요합니다.",
    "UNSUPPORTED_FILE_TYPE": "지원하지 않는 파일 형식입니다.",
}


def space_owner_user_id(space: Space) -> int | None:
    raw_owner_id = str(space.owner_id or "").strip()
    if raw_owner_id.startswith("u_"):
        raw_owner_id = raw_owner_id[2:]
    if not raw_owner_id.isdigit():
        return None
    return int(raw_owner_id)


def _notification_owner_user_id(
    verification_request: SpaceVerificationRequest,
    space: Space,
) -> int | None:
    try:
        return int(verification_request.requester_user_id)
    except (TypeError, ValueError):
        return space_owner_user_id(space)


def space_verification_expires_at(request: SpaceVerificationRequest) -> datetime | None:
    if request.submitted_at is None:
        return None
    if request.status not in {"REQUESTED", "IN_REVIEW"}:
        return None
    return request.submitted_at + timedelta(hours=SPACE_VERIFICATION_EXPIRES_HOURS)


def _space_verification_failure_codes(verification_request: SpaceVerificationRequest) -> list[str]:
    review_result = verification_request.ocr_review_result if isinstance(verification_request.ocr_review_result, dict) else {}
    raw_reasons = review_result.get("reasons")
    if isinstance(raw_reasons, list):
        return [str(reason) for reason in raw_reasons if str(reason).strip()]
    return []


def _space_verification_failure_labels(verification_request: SpaceVerificationRequest) -> list[str]:
    return [
        SPACE_VERIFICATION_FAILURE_LABELS.get(code, code)
        for code in _space_verification_failure_codes(verification_request)
    ]


def _space_verification_failed_body(verification_request: SpaceVerificationRequest) -> str:
    labels = _space_verification_failure_labels(verification_request)
    if not labels:
        return "공간 검증 기준을 충족하지 못했습니다. 제출한 서류를 확인한 뒤 다시 요청해 주세요."
    return f"공간 검증 기준을 충족하지 못했습니다. 사유: {', '.join(labels)}"


async def enqueue_space_verification_review_notifications(
    db: AsyncSession,
    *,
    verification_request: SpaceVerificationRequest,
    space: Space,
) -> int:
    requester_id = int(verification_request.requester_user_id)
    links = space_verification_link_pair(verification_request.id)
    user_result = await db.execute(
        select(User.id).where(
            User.deleted_at.is_(None),
            User.status == UserStatus.ACTIVE,
            User.id != requester_id,
        )
    )
    reviewer_ids = [int(user_id) for user_id in user_result.scalars().all()]
    for reviewer_id in reviewer_ids:
        await enqueue_push_notification(
            db,
            user_id=reviewer_id,
            notification_type=PushNotificationType.SYSTEM_NOTICE,
            category="peer_verification_request",
            action_code=SPACE_VERIFICATION_REQUIRED_ACTION,
            title="공간 진위 여부 검증 요청",
            body="24시간내에 공간 진위 여부 검증을 진행해주세요",
            target_endpoint=f"/api/space-verification-requests/{verification_request.id}",
            target_method="GET",
            target_params={
                "request_id": int(verification_request.id),
                "space_id": int(space.id),
            },
            payload={
                "action_code": SPACE_VERIFICATION_REQUIRED_ACTION,
                "verification_request_id": int(verification_request.id),
                "space_id": int(space.id),
                "space_name": space.name,
                "deep_link": links["deep_link"],
                "universal_link": links["universal_link"],
                "open_link": links["open_link"],
                "expires_at": space_verification_expires_at(verification_request).isoformat()
                if space_verification_expires_at(verification_request)
                else None,
            },
        )
    return len(reviewer_ids)


async def enqueue_space_verification_owner_failed_notification(
    db: AsyncSession,
    *,
    verification_request: SpaceVerificationRequest,
    space: Space,
    reason: str,
) -> None:
    owner_id = _notification_owner_user_id(verification_request, space)
    if owner_id is None:
        return
    links = space_verification_link_pair(verification_request.id)
    failure_codes = _space_verification_failure_codes(verification_request)
    failure_labels = _space_verification_failure_labels(verification_request)
    await enqueue_push_notification(
        db,
        user_id=owner_id,
        notification_type=PushNotificationType.SYSTEM_NOTICE,
        category="normal",
        action_code=SPACE_VERIFICATION_FAILED_ACTION,
        title="공간 진위 여부 검증이 되지 않았습니다",
        body=_space_verification_failed_body(verification_request),
        target_endpoint=f"/api/space-verification-requests/{verification_request.id}",
        target_method="GET",
        target_params={
            "request_id": int(verification_request.id),
            "space_id": int(space.id),
        },
        payload={
            "action_code": SPACE_VERIFICATION_FAILED_ACTION,
            "verification_request_id": int(verification_request.id),
            "space_id": int(space.id),
            "space_name": space.name,
            "deep_link": links["deep_link"],
            "universal_link": links["universal_link"],
            "open_link": links["open_link"],
            "reason": reason,
            "failure_reason_codes": failure_codes,
            "failure_reason_labels": failure_labels,
        },
    )


async def enqueue_space_verification_owner_approved_notification(
    db: AsyncSession,
    *,
    verification_request: SpaceVerificationRequest,
    space: Space,
) -> None:
    owner_id = _notification_owner_user_id(verification_request, space)
    if owner_id is None:
        return
    links = space_verification_link_pair(verification_request.id)
    await enqueue_push_notification(
        db,
        user_id=owner_id,
        notification_type=PushNotificationType.SYSTEM_NOTICE,
        category="normal",
        action_code=SPACE_VERIFICATION_APPROVED_ACTION,
        title="공간이 검증 완료 되었습니다.",
        body=f"{space.name} 공간이 검증 완료 되었습니다.",
        target_endpoint=f"/api/space-verification-requests/{verification_request.id}",
        target_method="GET",
        target_params={
            "request_id": int(verification_request.id),
            "space_id": int(space.id),
        },
        payload={
            "action_code": SPACE_VERIFICATION_APPROVED_ACTION,
            "verification_request_id": int(verification_request.id),
            "space_id": int(space.id),
            "space_name": space.name,
            "deep_link": links["deep_link"],
            "universal_link": links["universal_link"],
            "open_link": links["open_link"],
        },
    )


async def mark_space_verification_requested(
    db: AsyncSession,
    *,
    verification_request: SpaceVerificationRequest,
    space: Space,
) -> int:
    space.is_verified = False
    space.verification_status = "REQUESTED"
    space.verified_at = None
    space.last_verification_request_id = int(verification_request.id)
    return 0


async def _lock_verification_space(
    db: AsyncSession, verification_request: SpaceVerificationRequest,
) -> Space | None:
    # All decisions and expiry take locks in the same order: space, then request.
    # Refresh both: the worker may have loaded them before a newer approval.
    space = (await db.execute(
        select(Space).where(Space.id == verification_request.space_id)
        .with_for_update().execution_options(populate_existing=True)
    )).scalar_one_or_none()
    await db.refresh(
        verification_request, attribute_names=["status", "decided_at", "deleted_at"],
        with_for_update=True,
    )
    return space


async def require_current_space_verification(
    db: AsyncSession, verification_request: SpaceVerificationRequest,
) -> Space:
    space = await _lock_verification_space(db, verification_request)
    if (space is None or space.deleted_at is not None
            or verification_request.deleted_at is not None
            or verification_request.status not in {"REQUESTED", "IN_REVIEW"}
            or space.last_verification_request_id != verification_request.id
            or space.verification_status not in {"REQUESTED", "IN_REVIEW"}):
        raise HTTPException(status_code=409, detail={
            "code": "SPACE_VERIFICATION_NOT_CURRENT",
            "content": "현재 검토 가능한 최신 공간 검증 요청이 아닙니다. 최신 상태를 확인해 주세요.",
        })
    return space


async def approve_space_verification(
    db: AsyncSession,
    *,
    verification_request: SpaceVerificationRequest,
    review: SpaceVerificationReview,
) -> None:
    space = await require_current_space_verification(db, verification_request)
    verification_request.status = "APPROVED"
    verification_request.decided_at = datetime.utcnow()
    if space is not None:
        space.is_verified = True
        space.verification_status = "APPROVED"
        space.verified_at = verification_request.decided_at
        space.last_verification_request_id = int(verification_request.id)
        if verification_request.verification_type == "RELATION_BASED":
            owner_id = space_owner_user_id(space)
            if owner_id is not None:
                await award_verification_completed_badge(
                    db,
                    user_id=owner_id,
                    verification_kind="space",
                    verification_request_id=int(verification_request.id),
                    target_id=int(space.id),
                )
        await enqueue_space_verification_owner_approved_notification(
            db,
            verification_request=verification_request,
            space=space,
        )

    await create_token(
        db,
        user_id=int(review.reviewer_user_id),
        token_type=TokenType.CARE,
        source=TokenSource.PEER_ENDORSEMENT_SUCCESS,
        amount=3.0,
        space_id=int(verification_request.space_id),
        approver_id=int(review.reviewer_user_id),
        approver_role="space_verification_reviewer",
        evidence={
            "verification_request_id": int(verification_request.id),
            "decision": review.decision,
        },
        token_metadata={
            "space_id": int(verification_request.space_id),
            "verification_request_id": int(verification_request.id),
            "endorsement_opt_in": bool(review.endorsement_opt_in),
        },
    )


async def approve_official_space_verification(
    db: AsyncSession,
    *,
    verification_request: SpaceVerificationRequest,
    space: Space,
) -> None:
    space = await require_current_space_verification(db, verification_request)
    verification_request.status = "APPROVED"
    verification_request.decided_at = datetime.utcnow()
    space.is_verified = True
    space.verification_status = "APPROVED"
    space.verified_at = verification_request.decided_at
    space.last_verification_request_id = int(verification_request.id)
    await enqueue_space_verification_owner_approved_notification(
        db,
        verification_request=verification_request,
        space=space,
    )


async def reject_space_verification(
    db: AsyncSession,
    *,
    verification_request: SpaceVerificationRequest,
) -> None:
    space = await require_current_space_verification(db, verification_request)
    verification_request.status = "REJECTED"
    verification_request.decided_at = datetime.utcnow()
    if space is not None:
        space.is_verified = False
        space.verification_status = "REJECTED"
        space.verified_at = None
        space.last_verification_request_id = int(verification_request.id)
        await enqueue_space_verification_owner_failed_notification(
            db,
            verification_request=verification_request,
            space=space,
            reason="REJECTED",
        )


async def request_space_verification_changes(
    db: AsyncSession,
    *,
    verification_request: SpaceVerificationRequest,
) -> None:
    space = await require_current_space_verification(db, verification_request)
    verification_request.status = "IN_REVIEW"
    verification_request.decided_at = None
    if space is not None:
        space.is_verified = False
        space.verification_status = "IN_REVIEW"
        space.verified_at = None
        space.last_verification_request_id = int(verification_request.id)


async def expire_stale_space_verification_requests(db: AsyncSession, *, now: datetime | None = None) -> int:
    current = now or datetime.utcnow()
    cutoff = current - timedelta(hours=SPACE_VERIFICATION_EXPIRES_HOURS)
    result = await db.execute(
        select(SpaceVerificationRequest)
        .where(
            SpaceVerificationRequest.deleted_at.is_(None),
            SpaceVerificationRequest.status.in_(["REQUESTED", "IN_REVIEW"]),
            SpaceVerificationRequest.submitted_at <= cutoff,
        )
        .options(selectinload(SpaceVerificationRequest.space))
        .order_by(SpaceVerificationRequest.submitted_at.asc(), SpaceVerificationRequest.id.asc())
        .limit(200)
    )
    requests = list(result.scalars().all())
    expired_count = 0
    for request in requests:
        space = await _lock_verification_space(db, request)
        if request.deleted_at is not None or request.status not in {"REQUESTED", "IN_REVIEW"}:
            continue
        request.status = "EXPIRED"
        request.decided_at = current
        expired_count += 1
        if (space is not None and space.deleted_at is None
                and space.last_verification_request_id == request.id
                and space.verification_status in {"REQUESTED", "IN_REVIEW"}):
            space.is_verified = False
            space.verification_status = "EXPIRED"
            space.verified_at = None
            space.last_verification_request_id = int(request.id)
            await enqueue_space_verification_owner_failed_notification(
                db,
                verification_request=request,
                space=space,
                reason="EXPIRED",
            )
    await db.flush()
    return expired_count
