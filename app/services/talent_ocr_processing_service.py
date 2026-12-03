"""Finite OCR retries. Safe metadata only, no response messages or document copies."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select, update
from starlette.concurrency import run_in_threadpool

from app.models.talent_verifications import TalentVerificationRequest
from app.models.users import User
from app.models.push_notifications import PushNotification
from app.services.deep_link_service import talent_verification_link_pair
from app.schemas.notifications import PushNotificationType
from app.services.push_notification_service import enqueue_push_notification
from app.services.talent_verification_ocr_service import review_official_talent_verification_documents
from app.services.talent_verification_policy_service import approve_official_talent_verification_automatically, reject_talent_verification
from app.utils.file_util import S3FileUtil

MAX_ATTEMPTS = 3
BACKOFF = (timedelta(minutes=1), timedelta(minutes=5))
MESSAGE = "시스템 처리 문제로 재능 검증을 완료하지 못했습니다. 서류 기준 미달로 반려된 것이 아닙니다."
CONTACT_MESSAGE = MESSAGE + " 관리자에게 문의해 주세요."
RETRY_MESSAGE = MESSAGE + " 자동으로 다시 확인 중입니다. 잠시 후 다시 확인해 주세요."
CODES = {"OCR_ACCESS_DENIED", "OCR_REQUEST_INVALID", "OCR_RATE_LIMIT", "OCR_UPSTREAM_UNAVAILABLE", "OCR_CONFIGURATION_REQUIRED", "OCR_ATTACHMENT_UNAVAILABLE"}
CATEGORIES = {"CONFIGURATION", "REQUEST", "RATE_LIMIT", "UPSTREAM", "ATTACHMENT"}


def now():
    return datetime.utcnow()


def safe_error(value):
    value = value if isinstance(value, dict) else {}
    return {"code": value.get("code") if value.get("code") in CODES else "OCR_CONFIGURATION_REQUIRED",
            "category": value.get("category") if value.get("category") in CATEGORIES else "CONFIGURATION",
            "retryable": value.get("retryable") is True,
            "http_status": value.get("http_status") if type(value.get("http_status")) is int and 100 <= value["http_status"] <= 599 else None,
            "error_type": value.get("error_type") if value.get("error_type") in {"HTTPStatusError", "TimeoutException", "RequestError", "GoogleResponseError", "Exception"} else "Exception"}


def same_talent(row):
    # Both request forms resolve to this canonical master ID.
    if row.talent_id is not None:
        return TalentVerificationRequest.talent_id == row.talent_id
    if row.user_talent_id is not None:
        return TalentVerificationRequest.user_talent_id == row.user_talent_id
    return (TalentVerificationRequest.talent_name == row.talent_name) & (TalentVerificationRequest.talent_category.is_not_distinct_from(row.talent_category))


async def supersede_pending(db, row):
    previous = (await db.execute(select(TalentVerificationRequest).where(
        TalentVerificationRequest.requester_user_id == row.requester_user_id,
        TalentVerificationRequest.verification_type == "OFFICIAL", same_talent(row),
        TalentVerificationRequest.status.in_(["OCR_RETRY_PENDING", "OCR_FAILED"]),
        TalentVerificationRequest.deleted_at.is_(None),
    ).with_for_update().execution_options(populate_existing=True))).scalars().all()
    for old in previous:
        await cancel_issue_notices(db, old.id)
        old.status, old.ocr_next_attempt_at = "CANCELLED", None
        old.ocr_processing_state = {**(old.ocr_processing_state or {}), "stopped_reason": "NEW_SUBMISSION"}


async def lock_request(db, request_id):
    row = (await db.execute(select(TalentVerificationRequest).where(
        TalentVerificationRequest.id == request_id, TalentVerificationRequest.deleted_at.is_(None),
    ).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, detail={"code": "TALENT_VERIFICATION_REQUEST_NOT_FOUND"})
    return row


async def cancel_request(db, request_id, user_id):
    row = await lock_request(db, request_id)
    if row.requester_user_id != user_id:
        raise HTTPException(403, detail={"code": "VERIFICATION_REQUEST_OWNER_REQUIRED"})
    if row.status not in {"REQUESTED", "IN_REVIEW", "OCR_RETRY_PENDING", "OCR_FAILED"}:
        raise HTTPException(409, detail={"code": "TALENT_VERIFICATION_ALREADY_DECIDED"})
    await cancel_issue_notices(db, row.id)
    row.status, row.ocr_next_attempt_at = "CANCELLED", None
    row.ocr_processing_state = {**(row.ocr_processing_state or {}), "stopped_reason": "USER_CANCELLED"}
    return row


async def notify_problem(db, row, state, final):
    flag = "final_notice_saved" if final else "retry_notice_saved"
    if state.get(flag):
        return
    if final:
        await cancel_issue_notices(db, row.id)
    await enqueue_push_notification(db, user_id=row.requester_user_id,
        notification_type=PushNotificationType.SYSTEM_NOTICE, category="normal",
        action_code="TALENT_VERIFICATION_PROCESSING_ISSUE",
        title="재능 검증 처리 안내", body=CONTACT_MESSAGE if final else RETRY_MESSAGE,
        target_endpoint=f"/api/talent-verification-requests/{row.id}", target_method="GET",
        target_params={"request_id": row.id}, payload={"verification_request_id": row.id,
            "processing_status": row.status, "error_code": state["last_error"]["code"], "final": final,
            **talent_verification_link_pair(row.id)})
    state[flag] = True


async def load_files(row):
    def read(file):
        body = S3FileUtil().get_object(file["key"])["Body"].read(15 * 1024 * 1024 + 1)
        if len(body) > 15 * 1024 * 1024:
            raise ValueError("attachment_size_limit")
        return {**file, "body": body}
    return [await run_in_threadpool(read, file) for file in (row.attachment_files or [])]


async def process_attempt(db, row, *, files=None):
    """Caller owns the request row lock (or a new, uncommitted request)."""
    state = deepcopy(row.ocr_processing_state or {})
    attempts = int(state.get("attempts", 0))
    if row.verification_type != "OFFICIAL" or row.status not in {"REQUESTED", "OCR_RETRY_PENDING"} or attempts >= MAX_ATTEMPTS:
        return
    newer = (await db.execute(select(TalentVerificationRequest.id).where(
        TalentVerificationRequest.requester_user_id == row.requester_user_id,
        TalentVerificationRequest.verification_type == "OFFICIAL", same_talent(row),
        TalentVerificationRequest.id > row.id, TalentVerificationRequest.deleted_at.is_(None),
    ).limit(1))).first()
    if newer:
        await cancel_issue_notices(db, row.id)
        row.status, row.ocr_next_attempt_at = "CANCELLED", None
        row.ocr_processing_state = {**state, "stopped_reason": "NEW_SUBMISSION"}
        return
    attempts += 1
    try:
        async with asyncio.timeout(60):
            loaded = files if files is not None else await load_files(row)
            if not loaded:
                raise ValueError("attachment_missing")
            applicant = await db.get(User, row.requester_user_id)
            result = await review_official_talent_verification_documents(applicant=applicant,
                talent_name=row.talent_name, talent_category=row.talent_category, files=loaded)
    except Exception:
        result = {"status": "TECHNICAL_ERROR", "technical_error": {"code": "OCR_UPSTREAM_UNAVAILABLE",
            "category": "UPSTREAM", "retryable": True}}
    instant = now()  # Schedule from completion, even after a long timeout.
    state.update(version=1, attempts=attempts, max_attempts=MAX_ATTEMPTS)
    history = list(state.get("history", []))
    row.ocr_next_attempt_at = None
    if result["status"] in {"APPROVED", "REJECTED"}:
        row.ocr_review_result = result
        history.append({"attempt": attempts, "at": instant.isoformat(), "outcome": result["status"]})
        state.update(last_error=None, history=history[-MAX_ATTEMPTS:], completed_at=instant.isoformat())
        row.ocr_processing_state = state
        if result["status"] == "APPROVED":
            await approve_official_talent_verification_automatically(db, verification_request=row)
        else:
            await reject_talent_verification(db, verification_request=row)
        return
    error = safe_error(result.get("technical_error"))
    row.ocr_review_result = {"status": "TECHNICAL_ERROR", "technical_error": error}
    final = not error["retryable"] or attempts >= MAX_ATTEMPTS
    row.status = "OCR_FAILED" if final else "OCR_RETRY_PENDING"
    if not final:
        row.ocr_next_attempt_at = instant + BACKOFF[attempts - 1]
    history.append({"attempt": attempts, "at": instant.isoformat(), "outcome": row.status, **error})
    state.update(last_error=error, history=history[-MAX_ATTEMPTS:], final_failed_at=instant.isoformat() if final else None)
    await notify_problem(db, row, state, final)
    row.ocr_processing_state = state


async def process_due(db, limit=1):
    done = 0
    for _ in range(limit):
        row = (await db.execute(select(TalentVerificationRequest).where(
            TalentVerificationRequest.verification_type == "OFFICIAL",
            TalentVerificationRequest.status == "OCR_RETRY_PENDING",
            TalentVerificationRequest.ocr_processing_state["version"].astext == "1",
            TalentVerificationRequest.deleted_at.is_(None),
            TalentVerificationRequest.ocr_next_attempt_at <= now(),
        ).order_by(TalentVerificationRequest.ocr_next_attempt_at, TalentVerificationRequest.id)
          .limit(1).with_for_update(skip_locked=True).execution_options(populate_existing=True))).scalar_one_or_none()
        if row is None:
            break
        await process_attempt(db, row)
        await db.commit()
        done += 1
    return done


async def cancel_issue_notices(db, request_id):
    """Stop only unsent notices for this new processing action; preserve sent history."""
    await db.execute(update(PushNotification).where(
        PushNotification.payload["action_code"].astext == "TALENT_VERIFICATION_PROCESSING_ISSUE",
        PushNotification.payload["verification_request_id"].astext == str(request_id),
        PushNotification.delivery_status == "QUEUED", PushNotification.deleted_at.is_(None),
    ).values(deleted_at=now()))
