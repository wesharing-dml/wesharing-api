from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.talent_verifications import TalentVerificationRequest, TalentVerificationReview
from app.schemas.notifications import PushNotificationType
from app.schemas.tokens import TokenSource, TokenType
from app.services.badge_policy_service import award_verification_completed_badge
from app.services.deep_link_service import talent_verification_link_pair
from app.services.push_notification_service import enqueue_push_notification
from app.services.token_service import create_token


TALENT_VERIFICATION_APPROVED_ACTION = "TALENT_VERIFICATION_APPROVED"
TALENT_VERIFICATION_FAILED_ACTION = "TALENT_VERIFICATION_FAILED"
TALENT_VERIFICATION_FAILURE_LABELS = {
    "file_visibility": "첨부 서류의 주요 정보를 확인할 수 없습니다.",
    "document_type_recognized": "지원하는 재능 검증 서류 유형을 확인할 수 없습니다.",
    "required_fields_present": "검증에 필요한 서류 정보가 부족합니다.",
    "holder_name_match": "서류의 이름이 신청자 정보와 일치하지 않습니다.",
    "talent_relevance": "첨부 서류와 신청한 재능의 관련성을 확인할 수 없습니다.",
    "issuer_name_present": "발급 기관명을 확인할 수 없습니다.",
    "issue_date_present": "발급일을 확인할 수 없습니다.",
    "expiry_date_valid": "서류 유효기간이 검증 기준을 충족하지 않습니다.",
    "field_confidence": "서류 인식 신뢰도가 기준보다 낮습니다.",
    "TALENT_VERIFICATION_OCR_DISABLED": "재능 검증 OCR 설정이 비활성화되어 있습니다.",
    "GOOGLE_VISION_API_KEY_REQUIRED": "이미지 OCR 설정이 완료되지 않았습니다.",
    "PDF_TEXT_NOT_EXTRACTABLE_DOCUMENT_OCR_REQUIRED": "PDF에서 텍스트를 추출할 수 없어 OCR 처리가 필요합니다.",
    "UNSUPPORTED_FILE_TYPE": "지원하지 않는 파일 형식입니다.",
}


def _talent_verification_failure_codes(verification_request: TalentVerificationRequest) -> list[str]:
    review_result = verification_request.ocr_review_result if isinstance(verification_request.ocr_review_result, dict) else {}
    raw_reasons = review_result.get("reasons")
    if isinstance(raw_reasons, list):
        return [str(reason) for reason in raw_reasons if str(reason).strip()]
    return []


def _talent_verification_failure_labels(verification_request: TalentVerificationRequest) -> list[str]:
    return [
        TALENT_VERIFICATION_FAILURE_LABELS.get(code, code)
        for code in _talent_verification_failure_codes(verification_request)
    ]


def _talent_verification_failed_body(
    verification_request: TalentVerificationRequest,
    *,
    reason_note: str | None = None,
) -> str:
    note = str(reason_note or "").strip()
    if note:
        return f"재능 검증 기준을 충족하지 못했습니다. 사유: {note}"
    labels = _talent_verification_failure_labels(verification_request)
    if not labels:
        return "재능 검증 기준을 충족하지 못했습니다. 제출한 서류를 확인한 뒤 다시 요청해 주세요."
    return f"재능 검증 기준을 충족하지 못했습니다. 사유: {', '.join(labels)}"


async def _enqueue_talent_verification_approved_notification(
    db: AsyncSession,
    *,
    verification_request: TalentVerificationRequest,
) -> None:
    links = talent_verification_link_pair(verification_request.id)
    await enqueue_push_notification(
        db,
        user_id=int(verification_request.requester_user_id),
        notification_type=PushNotificationType.SYSTEM_NOTICE,
        category="normal",
        action_code=TALENT_VERIFICATION_APPROVED_ACTION,
        title="재능이 검증 완료 되었습니다.",
        body="재능이 검증 완료 되었습니다.",
        target_endpoint=f"/api/talent-verification-requests/{verification_request.id}",
        target_method="GET",
        target_params={
            "request_id": int(verification_request.id),
            "talent_id": int(verification_request.talent_id) if verification_request.talent_id is not None else None,
            "user_talent_id": int(verification_request.user_talent_id) if verification_request.user_talent_id is not None else None,
        },
        payload={
            "verification_request_id": int(verification_request.id),
            "verification_type": verification_request.verification_type,
            "talent_id": int(verification_request.talent_id) if verification_request.talent_id is not None else None,
            "user_talent_id": int(verification_request.user_talent_id) if verification_request.user_talent_id is not None else None,
            "talent_name": verification_request.talent_name,
            "badge_code": "VERIFICATION_COMPLETED",
            "deep_link": links["deep_link"],
            "universal_link": links["universal_link"],
            "open_link": links["open_link"],
        },
    )


async def _enqueue_talent_verification_failed_notification(
    db: AsyncSession,
    *,
    verification_request: TalentVerificationRequest,
    reason_note: str | None = None,
) -> None:
    links = talent_verification_link_pair(verification_request.id)
    failure_codes = _talent_verification_failure_codes(verification_request)
    failure_labels = _talent_verification_failure_labels(verification_request)
    await enqueue_push_notification(
        db,
        user_id=int(verification_request.requester_user_id),
        notification_type=PushNotificationType.SYSTEM_NOTICE,
        category="normal",
        action_code=TALENT_VERIFICATION_FAILED_ACTION,
        title="재능 검증이 반려되었습니다.",
        body=_talent_verification_failed_body(verification_request, reason_note=reason_note),
        target_endpoint=f"/api/talent-verification-requests/{verification_request.id}",
        target_method="GET",
        target_params={
            "request_id": int(verification_request.id),
            "talent_id": int(verification_request.talent_id) if verification_request.talent_id is not None else None,
            "user_talent_id": int(verification_request.user_talent_id) if verification_request.user_talent_id is not None else None,
        },
        payload={
            "verification_request_id": int(verification_request.id),
            "verification_type": verification_request.verification_type,
            "talent_id": int(verification_request.talent_id) if verification_request.talent_id is not None else None,
            "user_talent_id": int(verification_request.user_talent_id) if verification_request.user_talent_id is not None else None,
            "talent_name": verification_request.talent_name,
            "failure_reason_codes": failure_codes,
            "failure_reason_labels": failure_labels,
            "failure_reason_note": str(reason_note or "").strip() or None,
            "deep_link": links["deep_link"],
            "universal_link": links["universal_link"],
            "open_link": links["open_link"],
        },
    )


async def approve_talent_verification(
    db: AsyncSession,
    *,
    verification_request: TalentVerificationRequest,
    review: TalentVerificationReview,
) -> None:
    await _stop_ocr_processing(db, verification_request, "APPROVED")
    verification_request.status = "APPROVED"
    verification_request.decided_at = datetime.utcnow()
    if verification_request.verification_type == "RELATION_BASED":
        await award_verification_completed_badge(
            db,
            user_id=int(verification_request.requester_user_id),
            verification_kind="talent",
            verification_request_id=int(verification_request.id),
            target_id=int(verification_request.talent_id) if verification_request.talent_id is not None else None,
        )
    await _enqueue_talent_verification_approved_notification(db, verification_request=verification_request)
    await create_token(
        db,
        user_id=int(review.reviewer_user_id),
        token_type=TokenType.CARE,
        source=TokenSource.PEER_ENDORSEMENT_SUCCESS,
        amount=3.0,
        approver_id=int(review.reviewer_user_id),
        approver_role="talent_verification_reviewer",
        evidence={
            "talent_verification_request_id": int(verification_request.id),
            "talent_name": verification_request.talent_name,
            "talent_category": verification_request.talent_category,
            "decision": review.decision,
        },
        token_metadata={
            "talent_verification_request_id": int(verification_request.id),
            "verification_type": verification_request.verification_type,
            "talent_id": int(verification_request.talent_id) if verification_request.talent_id is not None else None,
            "user_talent_id": int(verification_request.user_talent_id) if verification_request.user_talent_id is not None else None,
        },
    )


async def approve_official_talent_verification_automatically(
    db: AsyncSession,
    *,
    verification_request: TalentVerificationRequest,
) -> None:
    await _stop_ocr_processing(db, verification_request, "APPROVED")
    verification_request.status = "APPROVED"
    verification_request.decided_at = datetime.utcnow()
    await award_verification_completed_badge(
        db,
        user_id=int(verification_request.requester_user_id),
        verification_kind="talent",
        verification_request_id=int(verification_request.id),
        target_id=int(verification_request.talent_id) if verification_request.talent_id is not None else None,
    )
    await _enqueue_talent_verification_approved_notification(db, verification_request=verification_request)


async def reject_talent_verification(
    db: AsyncSession,
    *,
    verification_request: TalentVerificationRequest,
    reason_note: str | None = None,
) -> None:
    await _stop_ocr_processing(db, verification_request, "REJECTED")
    verification_request.status = "REJECTED"
    verification_request.decided_at = datetime.utcnow()
    await _enqueue_talent_verification_failed_notification(
        db,
        verification_request=verification_request,
        reason_note=reason_note,
    )


async def request_talent_verification_changes(
    *,
    db: AsyncSession,
    verification_request: TalentVerificationRequest,
) -> None:
    await _stop_ocr_processing(db, verification_request, "MANUAL_REVIEW")
    verification_request.status = "IN_REVIEW"
    verification_request.decided_at = None


async def _stop_ocr_processing(db, request, outcome):
    request.ocr_next_attempt_at = None
    state = getattr(request, "ocr_processing_state", None)
    if state:
        from app.services.talent_ocr_processing_service import cancel_issue_notices
        await cancel_issue_notices(db, request.id)
        request.ocr_processing_state = {**state, "stopped_reason": outcome}
