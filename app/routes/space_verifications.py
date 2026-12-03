from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config.db import get_async_db
from app.models.space_verifications import SpaceVerificationRequest, SpaceVerificationReview
from app.models.spaces import Space
from app.models.users import User
from app.routes.users import get_user_from_token
from app.schemas.space_verifications import (
    SpaceVerificationMetaResponse,
    SpaceVerificationRequestCreate,
    SpaceVerificationRequestListResponse,
    SpaceVerificationRequestResponse,
    SpaceVerificationReviewRequest,
    SpaceVerificationReviewResponse,
)
from app.services.deep_link_service import space_verification_link_pair
from app.services.space_verification_policy_service import (
    approve_official_space_verification,
    approve_space_verification,
    mark_space_verification_requested,
    reject_space_verification,
    request_space_verification_changes,
    require_current_space_verification,
    space_verification_expires_at,
)
from app.services.space_verification_ocr_service import official_ocr_policy, review_official_space_verification_documents
from app.utils.file_util import S3FileUtil
from app.services.file_access_service import private_file_response

router = APIRouter(dependencies=[Depends(private_file_response)])
logger = logging.getLogger(__name__)

ALLOWED_VERIFICATION_FILE_TYPES = {
    "application/pdf",
    "image/jpeg",
    "image/jpg",
    "image/png",
}
MAX_VERIFICATION_FILE_SIZE = 15 * 1024 * 1024

VERIFICATION_TYPE_LABELS = {
    "OFFICIAL": "공식 검증자",
    "RELATION_BASED": "관계 기반 검증",
}
STATUS_LABELS = {
    "REQUESTED": "검증 요청",
    "IN_REVIEW": "검토 중",
    "APPROVED": "검증 완료",
    "REJECTED": "검증 반려",
    "CANCELLED": "취소됨",
    "EXPIRED": "검증 만료",
}
INVALID_CREATE_REQUEST_MESSAGE = "검증 요청 데이터가 올바르지 않습니다. verification_type은 OFFICIAL 또는 RELATION_BASED로 보내주세요."
VERIFICATION_TYPE_FIELD_ALIASES = (
    "verification_type",
    "verificationType",
    "verification_method",
    "verificationMethod",
    "verification",
    "verificationMode",
    "verification_mode",
    "verifier_type",
    "verifierType",
    "method",
    "type",
)
REQUEST_NOTE_FIELD_ALIASES = ("request_note", "requestNote", "note")


def _space_owner_user_id(space: Space) -> int | None:
    raw_owner_id = str(space.owner_id or "").strip()
    if raw_owner_id.startswith("u_"):
        raw_owner_id = raw_owner_id[2:]
    if not raw_owner_id.isdigit():
        return None
    return int(raw_owner_id)


def _first_non_blank(payload: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = payload.get(key)
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _safe_payload_preview(payload: Any) -> Any:
    if not isinstance(payload, dict):
        return payload if isinstance(payload, (str, int, float, bool, type(None))) else type(payload).__name__
    preview: dict[str, Any] = {}
    for key, value in payload.items():
        if hasattr(value, "filename"):
            preview[key] = "<file>"
        elif isinstance(value, str):
            preview[key] = value[:120]
        elif isinstance(value, (int, float, bool)) or value is None:
            preview[key] = value
        else:
            preview[key] = type(value).__name__
    return preview


def _file_url(key: str) -> str:
    # Verification documents are private even when public image delivery is configured.
    return S3FileUtil().generate_download_presigned_url(key, expires_in=300)


def _validate_create_request_payload(payload: Any, *, request_note: str | None = None) -> SpaceVerificationRequestCreate:
    if isinstance(payload, str):
        payload = {"verification_type": payload}
    if not isinstance(payload, dict):
        raise ValueError("space verification payload must be an object or verification type string")

    normalized = dict(payload)
    verification_value = _first_non_blank(normalized, VERIFICATION_TYPE_FIELD_ALIASES)
    if verification_value is not None:
        normalized["verification_type"] = verification_value
    if request_note is not None and "request_note" not in normalized:
        normalized["request_note"] = request_note
    note_value = _first_non_blank(normalized, REQUEST_NOTE_FIELD_ALIASES)
    if note_value is not None:
        normalized["request_note"] = note_value
    try:
        return SpaceVerificationRequestCreate.model_validate(normalized)
    except Exception:
        logger.warning("Invalid space verification request payload: %s", _safe_payload_preview(payload))
        raise


async def _parse_create_request(
    http_request: Request,
    data: str | None,
    *,
    verification_type: str | None = None,
    request_note: str | None = None,
) -> SpaceVerificationRequestCreate:
    if data is not None and data.strip():
        try:
            raw_data: Any
            stripped = data.strip()
            if stripped.startswith(("{", "[", '"')):
                raw_data = json.loads(stripped)
            elif "=" in stripped and "&" in stripped:
                from urllib.parse import parse_qs

                raw_data = {key: values[-1] for key, values in parse_qs(stripped, keep_blank_values=True).items()}
            else:
                raw_data = stripped
            return _validate_create_request_payload(raw_data, request_note=request_note)
        except Exception as exc:
            raise HTTPException(status_code=422, detail={"code": "INVALID_VERIFICATION_REQUEST", "content": INVALID_CREATE_REQUEST_MESSAGE}) from exc

    content_type = (http_request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        try:
            return _validate_create_request_payload(await http_request.json())
        except Exception as exc:
            raise HTTPException(status_code=422, detail={"code": "INVALID_VERIFICATION_REQUEST", "content": INVALID_CREATE_REQUEST_MESSAGE}) from exc
    if verification_type:
        try:
            return _validate_create_request_payload({"verification_type": verification_type, "request_note": request_note})
        except Exception as exc:
            raise HTTPException(status_code=422, detail={"code": "INVALID_VERIFICATION_REQUEST", "content": INVALID_CREATE_REQUEST_MESSAGE}) from exc
    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        form = await http_request.form()
        form_payload = {key: value for key, value in form.multi_items() if isinstance(value, str)}
        if form_payload:
            try:
                return _validate_create_request_payload(form_payload)
            except Exception as exc:
                raise HTTPException(status_code=422, detail={"code": "INVALID_VERIFICATION_REQUEST", "content": INVALID_CREATE_REQUEST_MESSAGE}) from exc

    raise HTTPException(
        status_code=422,
        detail={"code": "VERIFICATION_REQUEST_DATA_REQUIRED", "content": "data JSON 또는 application/json 본문이 필요합니다."},
    )


async def _upload_verification_files(files: list[UploadFile] | None, user_id: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not files:
        return [], []
    s3 = S3FileUtil()
    uploaded_items: list[dict[str, Any]] = []
    ocr_items: list[dict[str, Any]] = []
    try:
        for index, file in enumerate(files):
            content_type = (file.content_type or "application/octet-stream").lower()
            if content_type not in ALLOWED_VERIFICATION_FILE_TYPES:
                raise HTTPException(status_code=400, detail={"code": "INVALID_VERIFICATION_FILE_TYPE", "content": "PDF, JPG, PNG 파일만 업로드할 수 있습니다."})
            body = await file.read()
            if len(body) > MAX_VERIFICATION_FILE_SIZE:
                raise HTTPException(status_code=400, detail={"code": "VERIFICATION_FILE_TOO_LARGE", "content": "검증 첨부 파일은 파일당 15MB 이하만 업로드할 수 있습니다."})
            file_key = s3.generate_file_key(file.filename or f"space_verification_{index}", "space_verification", str(user_id))
            result = s3.upload_file_bytes(file_key, body, content_type)
            uploaded_items.append(
                {
                    "key": result["file_key"],
                    "url": result.get("url"),
                    "filename": file.filename,
                    "content_type": content_type,
                    "size": len(body),
                    "sort": index,
                }
            )
            ocr_items.append(
                {
                    "key": result["file_key"],
                    "filename": file.filename,
                    "content_type": content_type,
                    "size": len(body),
                    "sort": index,
                    "body": body,
                }
            )
        return uploaded_items, ocr_items
    except Exception:
        for item in uploaded_items:
            try:
                s3.delete_file(str(item["key"]))
            except Exception:
                pass
        raise


def _attachments_with_urls(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    response: list[dict[str, Any]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        if not key:
            continue
        payload = dict(item)
        payload["url"] = _file_url(key)
        response.append(payload)
    return response


def _review_response(review: SpaceVerificationReview, reviewer: User | None = None) -> SpaceVerificationReviewResponse:
    reviewer_obj = reviewer or review.__dict__.get("reviewer")
    return SpaceVerificationReviewResponse(
        id=int(review.id),
        verification_request_id=int(review.verification_request_id),
        reviewer_user_id=int(review.reviewer_user_id),
        reviewer_name=getattr(reviewer_obj, "nickname", None) or getattr(reviewer_obj, "email", None),
        decision=review.decision,
        management_checks=review.management_checks,
        review_comment=review.review_comment,
        endorsement_opt_in=bool(review.endorsement_opt_in),
        submitted_at=review.submitted_at,
        created_at=review.created_at,
        updated_at=review.updated_at,
    )


def _request_response(request: SpaceVerificationRequest, *, viewer_id: int | None = None) -> SpaceVerificationRequestResponse:
    is_owner = viewer_id == int(request.requester_user_id)
    if not is_owner and request.verification_type != "RELATION_BASED":
        raise HTTPException(status_code=404, detail={"code": "VERIFICATION_REQUEST_NOT_FOUND", "content": "검증 요청을 찾을 수 없습니다."})
    requester = request.__dict__.get("requester")
    links = space_verification_link_pair(request.id)
    return SpaceVerificationRequestResponse(
        id=int(request.id),
        space_id=int(request.space_id),
        requester_user_id=int(request.requester_user_id),
        requester_name=getattr(requester, "nickname", None) or getattr(requester, "email", None),
        verification_type=request.verification_type,
        verification_type_label=VERIFICATION_TYPE_LABELS.get(request.verification_type, request.verification_type),
        status=request.status,
        status_label=STATUS_LABELS.get(request.status, request.status),
        attachment_files=_attachments_with_urls(request.attachment_files) if is_owner else [],
        ocr_review_result=request.ocr_review_result if is_owner else None,
        request_note=request.request_note,
        submitted_at=request.submitted_at,
        expires_at=space_verification_expires_at(request),
        decided_at=request.decided_at,
        deep_link=links["deep_link"],
        universal_link=links["universal_link"],
        open_link=links["open_link"],
        reviews=[_review_response(review) for review in (request.reviews or []) if review.deleted_at is None],
        created_at=request.created_at,
        updated_at=request.updated_at,
    )


async def _get_request_or_404(db: AsyncSession, request_id: int) -> SpaceVerificationRequest:
    result = await db.execute(
        select(SpaceVerificationRequest)
        .where(SpaceVerificationRequest.id == request_id, SpaceVerificationRequest.deleted_at.is_(None))
        .options(
            selectinload(SpaceVerificationRequest.requester),
            selectinload(SpaceVerificationRequest.space),
            selectinload(SpaceVerificationRequest.reviews).selectinload(SpaceVerificationReview.reviewer),
        )
    )
    request = result.scalar_one_or_none()
    if request is None:
        raise HTTPException(status_code=404, detail={"code": "SPACE_VERIFICATION_REQUEST_NOT_FOUND", "content": "공간 검증 요청을 찾을 수 없습니다."})
    return request


@router.get(
    "/space-verification-requests/meta",
    response_model=SpaceVerificationMetaResponse,
    openapi_extra={"summary": "공간 검증 요청 메타", "x-summary-kr": "공간 검증 요청 메타"},
)
async def get_space_verification_meta():
    return SpaceVerificationMetaResponse(
        verification_types=[
            {"value": "OFFICIAL", "label": "공식 검증자"},
            {"value": "RELATION_BASED", "label": "관계 기반 검증"},
        ],
        management_check_items=[
            {"key": "location_info_accurate", "label": "위치 정보의 정확성"},
            {"key": "operating_status_verified", "label": "공간 운영 및 사용가능 여부"},
            {"key": "space_photo_verified", "label": "공간 사진(필요시)"},
        ],
        decision_values=[
            {"value": "APPROVE", "label": "승인"},
            {"value": "REJECT", "label": "반려"},
            {"value": "REQUEST_CHANGES", "label": "보완 요청"},
        ],
        allowed_file_types=sorted(ALLOWED_VERIFICATION_FILE_TYPES),
        max_file_size_mb=MAX_VERIFICATION_FILE_SIZE // (1024 * 1024),
        official_auto_approval=True,
        official_ocr_policy=official_ocr_policy(),
    )


@router.post(
    "/spaces/{space_id}/verification-requests",
    response_model=SpaceVerificationRequestResponse,
    status_code=201,
    openapi_extra={
        "summary": "공간 검증 요청 생성",
        "x-summary-kr": "공간 검증 요청 생성",
        "description": (
            "공간 소유자는 최초 등록 중 또는 등록 이후에도 미검증·보완·반려·만료 공간의 검증을 요청할 수 있습니다. 정보·규칙 수정은 기존 승인을 해제하지 않습니다. "
            "이미 검증된 공간은 409 SPACE_ALREADY_VERIFIED로 거절하며 승인 상태를 유지합니다. multipart/form-data로 data(JSON 문자열)와 attachment_files(PDF/JPG/PNG)를 함께 보냅니다. "
            "OFFICIAL은 OCR 자동심사 승인 조건을 충족한 경우 시스템 자동 승인되고, RELATION_BASED는 회원 검토 요청으로 전환됩니다."
        ),
    },
)
async def create_space_verification_request(
    space_id: int,
    http_request: Request,
    data: str | None = Form(None, description="SpaceVerificationRequestCreate JSON 문자열"),
    verification_type: str | None = Form(None, description="검증자 유형. data JSON 대신 form field로도 허용"),
    request_note: str | None = Form(None, description="소유권 및 공간 관리 관련 요청 메모"),
    attachment_files: list[UploadFile] | None = File(None, description="검증 첨부 파일. PDF/JPG/PNG, 파일당 15MB 이하"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    request_data = await _parse_create_request(
        http_request,
        data,
        verification_type=verification_type,
        request_note=request_note,
    )

    space = (
        await db.execute(select(Space).where(Space.id == space_id, Space.deleted_at.is_(None)).with_for_update().execution_options(populate_existing=True))
    ).scalar_one_or_none()
    if space is None:
        raise HTTPException(status_code=404, detail={"code": "SPACE_NOT_FOUND", "content": "공간을 찾을 수 없습니다."})
    if _space_owner_user_id(space) != user_id:
        raise HTTPException(status_code=403, detail={"code": "SPACE_VERIFICATION_OWNER_REQUIRED", "content": "공간 등록자만 검증 요청을 생성할 수 있습니다."})

    if space.is_verified or space.verification_status in {"APPROVED", "VERIFIED"}:
        raise HTTPException(status_code=409, detail={"code": "SPACE_ALREADY_VERIFIED", "content": "이미 검증된 공간입니다. 정보·규칙을 수정해도 검증은 유지됩니다."})

    uploaded_items, ocr_items = await _upload_verification_files(attachment_files, user_id)
    if request_data.verification_type == "OFFICIAL" and not uploaded_items:
        raise HTTPException(
            status_code=400,
            detail={"code": "SPACE_VERIFICATION_FILE_REQUIRED", "content": "공식 검증은 소유권 또는 운영 권한을 증명할 수 있는 첨부 파일이 필요합니다."},
        )
    verification_request = SpaceVerificationRequest(
        space_id=space_id,
        requester_user_id=user_id,
        verification_type=request_data.verification_type,
        status="REQUESTED",
        attachment_files=uploaded_items,
        request_note=request_data.request_note,
        submitted_at=datetime.utcnow(),
    )
    verification_request.space = space
    db.add(verification_request)
    await db.flush()
    await mark_space_verification_requested(db, verification_request=verification_request, space=space)
    if request_data.verification_type == "OFFICIAL":
        ocr_result = await review_official_space_verification_documents(space=space, files=ocr_items)
        verification_request.ocr_review_result = ocr_result
        if ocr_result["status"] == "APPROVED":
            await approve_official_space_verification(db, verification_request=verification_request, space=space)
        elif ocr_result["status"] == "REJECTED":
            await reject_space_verification(db, verification_request=verification_request)
        else:
            await request_space_verification_changes(db, verification_request=verification_request)
    await db.commit()
    await db.refresh(verification_request)
    return _request_response(await _get_request_or_404(db, int(verification_request.id)), viewer_id=int(user_data["user_id"]))


@router.get(
    "/spaces/{space_id}/verification-requests",
    response_model=SpaceVerificationRequestListResponse,
    openapi_extra={"summary": "공간 검증 요청 목록", "x-summary-kr": "공간 검증 요청 목록"},
)
async def list_space_verification_requests(
    space_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    stmt = (
        select(SpaceVerificationRequest)
        .where(SpaceVerificationRequest.space_id == space_id, SpaceVerificationRequest.deleted_at.is_(None),
               or_(SpaceVerificationRequest.requester_user_id == int(user_data["user_id"]),
                   SpaceVerificationRequest.verification_type == "RELATION_BASED"))
        .options(
            selectinload(SpaceVerificationRequest.requester),
            selectinload(SpaceVerificationRequest.space),
            selectinload(SpaceVerificationRequest.reviews).selectinload(SpaceVerificationReview.reviewer),
        )
        .order_by(SpaceVerificationRequest.created_at.desc(), SpaceVerificationRequest.id.desc())
    )
    rows = list((await db.execute(stmt)).scalars().all())
    return SpaceVerificationRequestListResponse(items=[_request_response(row, viewer_id=int(user_data["user_id"])) for row in rows], total_count=len(rows))


@router.get(
    "/spaces/{space_id}/verification-requests/latest",
    response_model=SpaceVerificationRequestResponse,
    openapi_extra={"summary": "최근 공간 검증 요청 조회", "x-summary-kr": "최근 공간 검증 요청 조회"},
)
async def get_latest_space_verification_request(
    space_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    result = await db.execute(
        select(SpaceVerificationRequest.id)
        .where(SpaceVerificationRequest.space_id == space_id, SpaceVerificationRequest.deleted_at.is_(None))
        .order_by(SpaceVerificationRequest.created_at.desc(), SpaceVerificationRequest.id.desc())
        .limit(1)
    )
    request_id = result.scalar_one_or_none()
    if request_id is None:
        raise HTTPException(status_code=404, detail={"code": "SPACE_VERIFICATION_REQUEST_NOT_FOUND", "content": "공간 검증 요청을 찾을 수 없습니다."})
    return _request_response(await _get_request_or_404(db, int(request_id)), viewer_id=int(user_data["user_id"]))


@router.get(
    "/space-verification-requests/{request_id}",
    response_model=SpaceVerificationRequestResponse,
    openapi_extra={"summary": "공간 검증 요청 상세", "x-summary-kr": "공간 검증 요청 상세"},
)
async def get_space_verification_request(
    request_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    return _request_response(await _get_request_or_404(db, request_id), viewer_id=int(user_data["user_id"]))


@router.post(
    "/space-verification-requests/{request_id}/reviews",
    response_model=SpaceVerificationRequestResponse,
    openapi_extra={"summary": "공간 검증 리뷰 제출", "x-summary-kr": "공간 검증 리뷰 제출"},
)
async def submit_space_verification_review(
    request_id: int,
    request: SpaceVerificationReviewRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    verification_request = await _get_request_or_404(db, request_id)
    if verification_request.verification_type != "RELATION_BASED":
        raise HTTPException(
            status_code=409,
            detail={"code": "SPACE_VERIFICATION_REVIEW_NOT_ALLOWED", "content": "공식 검증 요청은 회원 검토를 제출할 수 없습니다."},
        )
    if int(verification_request.requester_user_id) == user_id:
        raise HTTPException(
            status_code=403,
            detail={"code": "SPACE_VERIFICATION_SELF_REVIEW_NOT_ALLOWED", "content": "본인이 생성한 공간 검증 요청은 직접 검토할 수 없습니다."},
        )
    if verification_request.status in {"APPROVED", "REJECTED", "CANCELLED", "EXPIRED"}:
        raise HTTPException(status_code=409, detail={"code": "SPACE_VERIFICATION_ALREADY_DECIDED", "content": "이미 최종 처리된 공간 검증 요청입니다."})

    await require_current_space_verification(db, verification_request)

    review_result = await db.execute(
        select(SpaceVerificationReview).where(
            SpaceVerificationReview.verification_request_id == request_id,
            SpaceVerificationReview.reviewer_user_id == user_id,
            SpaceVerificationReview.deleted_at.is_(None),
        )
    )
    review = review_result.scalar_one_or_none()
    if review is not None:
        raise HTTPException(
            status_code=409,
            detail={"code": "SPACE_VERIFICATION_REVIEW_ALREADY_SUBMITTED", "content": "이미 해당 공간 검증 요청에 검토를 제출했습니다."},
        )

    review = SpaceVerificationReview(
        verification_request_id=request_id,
        reviewer_user_id=user_id,
        decision=request.decision,
        management_checks=request.management_checks,
        review_comment=request.review_comment,
        endorsement_opt_in=request.endorsement_opt_in,
        submitted_at=datetime.utcnow(),
    )
    db.add(review)

    await db.flush()
    if request.decision == "APPROVE":
        await approve_space_verification(db, verification_request=verification_request, review=review)
    elif request.decision == "REJECT":
        await reject_space_verification(db, verification_request=verification_request)
    else:
        await request_space_verification_changes(db, verification_request=verification_request)

    await db.commit()
    return _request_response(await _get_request_or_404(db, request_id), viewer_id=int(user_data["user_id"]))
