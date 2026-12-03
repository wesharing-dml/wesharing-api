from __future__ import annotations

import secrets
import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config.base_config import config
from app.config.db import get_async_db
from app.models.talents import Talent
from app.models.talent_verifications import TalentVerificationRequest, TalentVerificationReview
from app.models.user_talents import UserTalent
from app.models.users import User
from app.routes.users import get_user_from_token
from app.schemas.talent_verifications import (
    TalentVerificationMetaResponse,
    TalentVerificationRequestCreate,
    TalentVerificationRequestListResponse,
    TalentVerificationRequestResponse,
    TalentVerificationReviewRequest,
    TalentVerificationReviewResponse,
)
from app.services.talent_verification_policy_service import (
    approve_talent_verification,
    reject_talent_verification,
    request_talent_verification_changes,
)
from app.services import talent_ocr_processing_service as ocr_processing
from app.services.talent_verification_ocr_service import (
    official_talent_ocr_policy,
)
from app.services.deep_link_service import talent_verification_link_pair
from app.utils.file_util import S3FileUtil
from app.services.file_access_service import private_file_response, require_file_user

router = APIRouter(dependencies=[Depends(private_file_response)])
logger = logging.getLogger(__name__)

ALLOWED_VERIFICATION_FILE_TYPES = {
    "application/pdf",
    "image/jpeg",
    "image/jpg",
    "image/png",
}
MAX_VERIFICATION_FILE_SIZE = 15 * 1024 * 1024
MAX_VERIFICATION_FILE_COUNT = 5
MAX_PORTFOLIO_URL_COUNT = 5

TALENT_CATEGORY_LABELS = {
    "TECH_REPAIR": "기술/수리",
    "DIGITAL_IT": "디지털/IT",
    "CARE_COUNSELING": "상담/케어",
    "EDU_ART": "교육/학습/예술",
    "OTHER": "기타",
}
VERIFICATION_TYPE_LABELS = {
    "OFFICIAL": "공식 검증자",
    "RELATION_BASED": "관계 기반 검증",
}
STATUS_LABELS = {
    "REQUESTED": "검증 요청",
    "IN_REVIEW": "검토 중",
    "OCR_RETRY_PENDING": "시스템 재확인 중",
    "OCR_FAILED": "시스템 처리 실패 · 관리자 확인 필요",
    "APPROVED": "검증 완료",
    "REJECTED": "검증 반려",
    "CANCELLED": "취소됨",
    "EXPIRED": "검증 만료",
}
INVALID_CREATE_REQUEST_MESSAGE = "검증 요청 데이터가 올바르지 않습니다. verification_type은 OFFICIAL 또는 RELATION_BASED로 보내주세요."

TALENT_OFFICIAL_ACCEPTED_DOCUMENTS: list[dict[str, object]] = [
    {
        "document_type": "CERTIFICATE",
        "label": "자격증",
        "accepted_criteria": "특정 기술·전문 역량을 보유했음을 증명하는 문서",
        "examples": ["국가자격증", "민간자격증", "협회 자격증", "기관 발급 자격증"],
    },
    {
        "document_type": "COMPLETION_CERTIFICATE",
        "label": "수료증",
        "accepted_criteria": "특정 교육·훈련·강의를 이수했음을 증명하는 문서",
        "examples": ["부트캠프 수료증", "온라인 강의 수료증", "워크숍 수료증", "교육기관 수료증"],
    },
    {
        "document_type": "DEGREE_CERTIFICATE",
        "label": "학위증",
        "accepted_criteria": "특정 전공 또는 학위를 취득했음을 증명하는 문서",
        "examples": ["학사 학위증", "석사 학위증", "박사 학위증", "졸업증명서"],
    },
]

TALENT_OFFICIAL_OCR_EXTRACTION_FIELDS: list[dict[str, object]] = [
    {
        "field_name": "document_type",
        "required": True,
        "description": "문서 유형",
        "applies_to": ["CERTIFICATE", "COMPLETION_CERTIFICATE", "DEGREE_CERTIFICATE"],
    },
    {
        "field_name": "holder_name",
        "required": True,
        "description": "자격증·수료증·학위증의 소유자 이름",
        "applies_to": ["CERTIFICATE", "COMPLETION_CERTIFICATE", "DEGREE_CERTIFICATE"],
    },
    {
        "field_name": "credential_name",
        "required": True,
        "description": "자격명, 과정명, 학위명 또는 전공명",
        "applies_to": ["CERTIFICATE", "COMPLETION_CERTIFICATE", "DEGREE_CERTIFICATE"],
    },
    {
        "field_name": "issuer_name",
        "required": True,
        "description": "발급기관, 교육기관, 학교명",
        "applies_to": ["CERTIFICATE", "COMPLETION_CERTIFICATE", "DEGREE_CERTIFICATE"],
    },
    {
        "field_name": "issue_date",
        "required": True,
        "description": "발급일, 수료일, 졸업일 중 확인 가능한 날짜",
        "applies_to": ["CERTIFICATE", "COMPLETION_CERTIFICATE", "DEGREE_CERTIFICATE"],
    },
    {
        "field_name": "expiry_date",
        "required": False,
        "conditional": True,
        "description": "유효기간 또는 만료일이 있는 경우만 추출",
        "applies_to": ["CERTIFICATE"],
    },
]

TALENT_OFFICIAL_OCR_APPROVAL_CRITERIA: list[dict[str, str]] = [
    {"criterion": "document_type", "approved_standard": "자격증, 수료증, 학위증 중 하나로 판독됨"},
    {"criterion": "holder_name", "approved_standard": "문서의 holder_name이 신청자 이름과 일치함"},
    {"criterion": "talent_relevance", "approved_standard": "credential_name이 선택한 재능 카테고리 또는 입력한 재능명과 관련 있음"},
    {"criterion": "issuer_name", "approved_standard": "issuer_name이 존재하고, 문서상 발급 주체로 확인됨"},
    {"criterion": "issue_date", "approved_standard": "issue_date가 추출됨"},
    {"criterion": "expiry_date", "approved_standard": "expiry_date가 있는 경우 현재 기준 만료되지 않음"},
    {"criterion": "ocr_confidence", "approved_standard": "필수 필드의 OCR 신뢰도 평균이 0.80 이상"},
    {"criterion": "file_visibility", "approved_standard": "문서 전체가 확인 가능하고 주요 정보가 가려지지 않음"},
]


def _file_url(key: str) -> str:
    # Verification documents are private even when public image delivery is configured.
    return S3FileUtil().generate_download_presigned_url(key, expires_in=300)


async def _parse_create_request(http_request: Request, data: str | None) -> TalentVerificationRequestCreate:
    if data is not None:
        try:
            return TalentVerificationRequestCreate.model_validate_json(data)
        except Exception as exc:
            raise HTTPException(status_code=422, detail={"code": "INVALID_TALENT_VERIFICATION_REQUEST", "content": INVALID_CREATE_REQUEST_MESSAGE}) from exc

    content_type = (http_request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        try:
            return TalentVerificationRequestCreate.model_validate(await http_request.json())
        except Exception as exc:
            raise HTTPException(status_code=422, detail={"code": "INVALID_TALENT_VERIFICATION_REQUEST", "content": INVALID_CREATE_REQUEST_MESSAGE}) from exc

    raise HTTPException(
        status_code=422,
        detail={"code": "TALENT_VERIFICATION_REQUEST_DATA_REQUIRED", "content": "data JSON 또는 application/json 본문이 필요합니다."},
    )


async def _upload_verification_files(files: list[UploadFile] | None, user_id: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not files:
        return [], []
    if len(files) > MAX_VERIFICATION_FILE_COUNT:
        raise HTTPException(status_code=400, detail={"code": "TOO_MANY_TALENT_VERIFICATION_FILES", "content": "검증 첨부 파일은 최대 5개까지 업로드할 수 있습니다."})

    s3 = S3FileUtil()
    uploaded_items: list[dict[str, Any]] = []
    ocr_items: list[dict[str, Any]] = []
    try:
        for index, file in enumerate(files):
            content_type = (file.content_type or "application/octet-stream").lower()
            if content_type not in ALLOWED_VERIFICATION_FILE_TYPES:
                raise HTTPException(status_code=400, detail={"code": "INVALID_TALENT_VERIFICATION_FILE_TYPE", "content": "PDF, JPG, PNG 파일만 업로드할 수 있습니다."})
            body = await file.read()
            if not body:
                raise HTTPException(status_code=400, detail={"code": "EMPTY_TALENT_VERIFICATION_FILE", "content": "내용이 없는 파일은 첨부할 수 없습니다."})
            if len(body) > MAX_VERIFICATION_FILE_SIZE:
                raise HTTPException(status_code=400, detail={"code": "TALENT_VERIFICATION_FILE_TOO_LARGE", "content": "검증 첨부 파일은 파일당 15MB 이하만 업로드할 수 있습니다."})
            file_key = s3.generate_file_key(file.filename or f"talent_verification_{index}", "talent_verification", str(user_id))
            result = s3.upload_file_bytes(file_key, body, content_type)
            item = {
                "key": result["file_key"],
                "url": result.get("url"),
                "filename": file.filename,
                "content_type": content_type,
                "size": len(body),
                "sort": index,
            }
            uploaded_items.append(item)
            ocr_items.append({**item, "body": body})
        return uploaded_items, ocr_items
    except HTTPException:
        for item in uploaded_items:
            try:
                s3.delete_file(str(item["key"]))
            except Exception:
                pass
        raise
    except Exception as exc:
        for item in uploaded_items:
            try:
                s3.delete_file(str(item["key"]))
            except Exception:
                pass
        logger.exception("Talent verification file upload failed: user_id=%s", user_id)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "TALENT_VERIFICATION_STORAGE_UNAVAILABLE",
                "content": "재능 검증 파일 저장 중 오류가 발생했습니다. 잠시 후 다시 시도해주세요.",
            },
        ) from exc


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


def _review_response(review: TalentVerificationReview, reviewer: User | None = None) -> TalentVerificationReviewResponse:
    reviewer_obj = reviewer or review.__dict__.get("reviewer")
    return TalentVerificationReviewResponse(
        id=int(review.id),
        verification_request_id=int(review.verification_request_id),
        reviewer_user_id=int(review.reviewer_user_id),
        reviewer_name=getattr(reviewer_obj, "nickname", None) or getattr(reviewer_obj, "email", None),
        decision=review.decision,
        review_comment=review.review_comment,
        endorsement_message=review.endorsement_message,
        submitted_at=review.submitted_at,
        created_at=review.created_at,
        updated_at=review.updated_at,
    )


def _request_response(
    request: TalentVerificationRequest, *, viewer_id: int | None = None, shared_recipient: bool = False,
) -> TalentVerificationRequestResponse:
    is_owner = viewer_id == int(request.requester_user_id)
    if not is_owner and request.verification_type != "RELATION_BASED":
        raise HTTPException(status_code=404, detail={"code": "VERIFICATION_REQUEST_NOT_FOUND", "content": "검증 요청을 찾을 수 없습니다."})
    can_read_attachments = is_owner or (
        shared_recipient and request.verification_type == "RELATION_BASED"
        and request.status not in {"CANCELLED", "EXPIRED"}
    )
    requester = request.__dict__.get("requester")
    share_url_path = f"/api/talent-verification-requests/share/{request.share_token}" if request.share_token else None
    links = talent_verification_link_pair(request.id)
    return TalentVerificationRequestResponse(
        id=int(request.id),
        requester_user_id=int(request.requester_user_id),
        requester_name=getattr(requester, "nickname", None) or getattr(requester, "email", None),
        user_talent_id=int(request.user_talent_id) if request.user_talent_id is not None else None,
        talent_id=int(request.talent_id) if request.talent_id is not None else None,
        talent_category=request.talent_category,
        talent_name=request.talent_name,
        verification_type=request.verification_type,
        verification_type_label=VERIFICATION_TYPE_LABELS.get(request.verification_type, request.verification_type),
        status=request.status,
        status_label=STATUS_LABELS.get(request.status, request.status),
        attachment_files=_attachments_with_urls(request.attachment_files) if can_read_attachments else [],
        ocr_review_result=request.ocr_review_result if is_owner else None,
        ocr_processing_state=request.ocr_processing_state if is_owner else None,
        ocr_next_attempt_at=request.ocr_next_attempt_at if is_owner else None,
        processing_message=(ocr_processing.CONTACT_MESSAGE if request.status == "OCR_FAILED" else ocr_processing.RETRY_MESSAGE)
            if is_owner and request.status in {"OCR_FAILED", "OCR_RETRY_PENDING"} else None,
        portfolio_urls=list(request.portfolio_urls or []),
        request_note=request.request_note,
        share_token=request.share_token if is_owner else None,
        share_url_path=share_url_path if is_owner else None,
        deep_link=links["deep_link"],
        universal_link=links["universal_link"],
        open_link=links["open_link"],
        submitted_at=request.submitted_at,
        decided_at=request.decided_at,
        reviews=[_review_response(review) for review in (request.reviews or []) if review.deleted_at is None],
        created_at=request.created_at,
        updated_at=request.updated_at,
    )


async def _get_request_or_404(db: AsyncSession, request_id: int) -> TalentVerificationRequest:
    result = await db.execute(
        select(TalentVerificationRequest)
        .where(TalentVerificationRequest.id == request_id, TalentVerificationRequest.deleted_at.is_(None))
        .options(
            selectinload(TalentVerificationRequest.requester),
            selectinload(TalentVerificationRequest.user_talent).selectinload(UserTalent.talent),
            selectinload(TalentVerificationRequest.talent),
            selectinload(TalentVerificationRequest.reviews).selectinload(TalentVerificationReview.reviewer),
        )
    )
    verification_request = result.scalar_one_or_none()
    if verification_request is None:
        raise HTTPException(status_code=404, detail={"code": "TALENT_VERIFICATION_REQUEST_NOT_FOUND", "content": "재능 검증 요청을 찾을 수 없습니다."})
    return verification_request


async def _get_request_by_share_token_or_404(db: AsyncSession, share_token: str) -> TalentVerificationRequest:
    result = await db.execute(
        select(TalentVerificationRequest.id).where(
            TalentVerificationRequest.share_token == share_token,
            TalentVerificationRequest.deleted_at.is_(None),
        )
    )
    request_id = result.scalar_one_or_none()
    if request_id is None:
        raise HTTPException(status_code=404, detail={"code": "TALENT_VERIFICATION_REQUEST_NOT_FOUND", "content": "재능 검증 요청을 찾을 수 없습니다."})
    return await _get_request_or_404(db, int(request_id))


async def _resolve_talent_reference(
    db: AsyncSession,
    *,
    user_id: int,
    request_data: TalentVerificationRequestCreate,
) -> tuple[int | None, int | None, str | None, str]:
    user_talent_id = request_data.user_talent_id
    talent_id = request_data.talent_id
    talent_category = request_data.talent_category
    talent_name = request_data.talent_name.strip()

    if user_talent_id is not None:
        user_talent = (
            await db.execute(
                select(UserTalent)
                .where(
                    UserTalent.id == user_talent_id,
                    UserTalent.user_id == user_id,
                    UserTalent.deleted_at.is_(None),
                )
                .options(selectinload(UserTalent.talent))
            )
        ).scalar_one_or_none()
        if user_talent is None:
            raise HTTPException(status_code=404, detail={"code": "USER_TALENT_NOT_FOUND", "content": "사용자 재능을 찾을 수 없습니다."})
        talent_id = int(user_talent.talent_id)
        if user_talent.talent is not None:
            talent_category = talent_category or user_talent.talent.category_name
            talent_name = talent_name or user_talent.talent.name
    elif talent_id is not None:
        talent = (await db.execute(select(Talent).where(Talent.id == talent_id, Talent.deleted_at.is_(None)))).scalar_one_or_none()
        if talent is None:
            raise HTTPException(status_code=404, detail={"code": "TALENT_NOT_FOUND", "content": "재능을 찾을 수 없습니다."})
        talent_category = talent_category or talent.category_name
        talent_name = talent_name or talent.name

    if not talent_name:
        raise HTTPException(status_code=422, detail={"code": "TALENT_NAME_REQUIRED", "content": "검증받을 재능명을 입력해주세요."})
    return user_talent_id, talent_id, talent_category, talent_name


@router.get(
    "/talent-verification-requests/meta",
    response_model=TalentVerificationMetaResponse,
    openapi_extra={"summary": "재능 검증 요청 메타", "x-summary-kr": "재능 검증 요청 메타"},
)
async def get_talent_verification_meta():
    return TalentVerificationMetaResponse(
        verification_types=[
            {"value": "OFFICIAL", "label": "공식 검증자"},
            {"value": "RELATION_BASED", "label": "관계 기반 검증"},
        ],
        talent_categories=[{"value": key, "label": value} for key, value in TALENT_CATEGORY_LABELS.items()],
        decision_values=[
            {"value": "APPROVE", "label": "승인"},
            {"value": "REJECT", "label": "반려"},
            {"value": "REQUEST_CHANGES", "label": "보완 요청"},
        ],
        allowed_file_types=["application/pdf", "image/jpeg", "image/png"],
        max_file_size_mb=15,
        max_file_count=MAX_VERIFICATION_FILE_COUNT,
        max_portfolio_url_count=MAX_PORTFOLIO_URL_COUNT,
        accepted_documents=TALENT_OFFICIAL_ACCEPTED_DOCUMENTS,
        ocr_extraction_fields=TALENT_OFFICIAL_OCR_EXTRACTION_FIELDS,
        ocr_approval_criteria=TALENT_OFFICIAL_OCR_APPROVAL_CRITERIA,
        official_ocr_policy={
            "scope": "TALENT_OFFICIAL_VERIFICATION",
            "auto_review_enabled": bool(config.TALENT_VERIFICATION_OCR_ENABLED),
            "engine_policy": official_talent_ocr_policy(),
            "accepted_document_types": [item["document_type"] for item in TALENT_OFFICIAL_ACCEPTED_DOCUMENTS],
            "accepted_documents": TALENT_OFFICIAL_ACCEPTED_DOCUMENTS,
            "required_extraction_fields": TALENT_OFFICIAL_OCR_EXTRACTION_FIELDS,
            "approval_criteria": TALENT_OFFICIAL_OCR_APPROVAL_CRITERIA,
            "minimum_required_field_average_confidence": 0.8,
            "holder_name_match": "holder_name must match the applicant name",
            "talent_relevance_match": "credential_name must be related to the selected talent category or submitted talent name",
            "description": "OCR을 정상 처리한 서류가 승인 기준을 모두 충족하면 APPROVED, 서류 기준을 충족하지 못하면 REJECTED입니다. 시스템 기술 오류는 반려가 아닌 OCR_RETRY_PENDING 또는 OCR_FAILED로 분리하며, 재확인 또는 관리자 문의를 안내합니다.",
        },
    )


@router.post(
    "/users/me/talent-verification-requests",
    response_model=TalentVerificationRequestResponse,
    status_code=201,
    openapi_extra={
        "summary": "재능 검증 요청 생성",
        "x-summary-kr": "재능 검증 요청 생성",
        "description": "재능 검증 요청을 생성합니다. 관계 기반 검증은 URL만(JSON), 파일만 또는 URL+파일(multipart) 제출을 지원합니다. 파일은 data(JSON 문자열)와 attachment_files(PDF/JPG/PNG, 최대 5개·각 15MB)를 보냅니다. 공식 검증은 파일 필수·기존 OCR 절차를 유지합니다. 관계 기반 수신자는 로그인 후 share_url_path로 조회하면 첨부를 열람할 수 있습니다.",
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": TalentVerificationRequestCreate.model_json_schema(),
                    "example": {"verification_type": "RELATION_BASED", "talent_name": "포토샵", "portfolio_urls": ["https://example.com/portfolio"]},
                },
                "multipart/form-data": {
                    "example": {"data": '{"verification_type":"RELATION_BASED","talent_name":"포토샵","portfolio_urls":["https://example.com/portfolio"]}'},
                },
            },
        },
    },
)
async def create_talent_verification_request(
    http_request: Request,
    data: str | None = Form(None, description="TalentVerificationRequestCreate JSON 문자열"),
    attachment_files: list[UploadFile] | None = File(None, description="검증 첨부 파일. PDF/JPG/PNG, 파일당 15MB 이하, 최대 5개"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    request_data = await _parse_create_request(http_request, data)
    portfolio_urls = [url.strip() for url in request_data.portfolio_urls if url and url.strip()]
    if len(portfolio_urls) > MAX_PORTFOLIO_URL_COUNT:
        raise HTTPException(status_code=400, detail={"code": "TOO_MANY_PORTFOLIO_URLS", "content": "포트폴리오 URL은 최대 5개까지 등록할 수 있습니다."})

    user_talent_id, talent_id, talent_category, talent_name = await _resolve_talent_reference(
        db,
        user_id=user_id,
        request_data=request_data,
    )
    uploaded_items, ocr_items = await _upload_verification_files(attachment_files, user_id)
    if request_data.verification_type == "OFFICIAL" and not uploaded_items:
        raise HTTPException(status_code=400, detail={"code": "TALENT_VERIFICATION_FILE_REQUIRED", "content": "공식 검증은 자격증, 수료증, 학위증 등 증빙 파일이 필요합니다."})
    share_token = secrets.token_urlsafe(24) if request_data.verification_type == "RELATION_BASED" else None
    verification_request = TalentVerificationRequest(
        requester_user_id=user_id,
        user_talent_id=user_talent_id,
        talent_id=talent_id,
        talent_category=talent_category,
        talent_name=talent_name,
        verification_type=request_data.verification_type,
        status="REQUESTED",
        attachment_files=uploaded_items,
        portfolio_urls=portfolio_urls,
        request_note=request_data.request_note,
        share_token=share_token,
        submitted_at=datetime.utcnow(),
    )
    try:
        if request_data.verification_type == "OFFICIAL":
            await ocr_processing.supersede_pending(db, verification_request)
        db.add(verification_request)
        await db.flush()
        if request_data.verification_type == "OFFICIAL":
            await ocr_processing.process_attempt(db, verification_request, files=ocr_items)
        await db.commit()
    except Exception:
        try:
            await db.rollback()
        finally:
            for item in uploaded_items:
                try:
                    S3FileUtil().delete_file(str(item["key"]))
                except Exception:
                    pass
        raise
    await db.refresh(verification_request)
    return _request_response(await _get_request_or_404(db, int(verification_request.id)), viewer_id=int(user_data["user_id"]))


@router.get(
    "/users/me/talent-verification-requests",
    response_model=TalentVerificationRequestListResponse,
    openapi_extra={"summary": "내 재능 검증 요청 목록", "x-summary-kr": "내 재능 검증 요청 목록"},
)
async def list_my_talent_verification_requests(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    stmt = (
        select(TalentVerificationRequest)
        .where(
            TalentVerificationRequest.requester_user_id == user_id,
            TalentVerificationRequest.deleted_at.is_(None),
        )
        .options(
            selectinload(TalentVerificationRequest.requester),
            selectinload(TalentVerificationRequest.user_talent).selectinload(UserTalent.talent),
            selectinload(TalentVerificationRequest.talent),
            selectinload(TalentVerificationRequest.reviews).selectinload(TalentVerificationReview.reviewer),
        )
        .order_by(TalentVerificationRequest.created_at.desc(), TalentVerificationRequest.id.desc())
    )
    rows = list((await db.execute(stmt)).scalars().all())
    return TalentVerificationRequestListResponse(items=[_request_response(row, viewer_id=int(user_data["user_id"])) for row in rows], total_count=len(rows))


@router.get(
    "/talent-verification-requests/share/{share_token}",
    response_model=TalentVerificationRequestResponse,
    openapi_extra={
        "summary": "재능 검증 공유 토큰 상세", "x-summary-kr": "재능 검증 공유 토큰 상세",
        "description": "로그인한 관계 기반 검증 수신자가 공유 토큰으로 조회합니다. 취소·만료되지 않은 요청의 attachment_files에 5분 유효 서명 URL을 반환합니다. 만료 시 같은 API를 다시 조회합니다. 숫자 ID 상세 조회는 타인 첨부를 반환하지 않으며 공식 검증 자료·OCR 결과는 신청자 전용입니다.",
        "responses": {"200": {"content": {"application/json": {"example": {
            "id": 1001, "requester_user_id": 10, "talent_name": "포토샵",
            "verification_type": "RELATION_BASED", "verification_type_label": "관계 기반 검증",
            "status": "REQUESTED", "status_label": "검증 요청",
            "portfolio_urls": ["https://example.com/portfolio"],
            "attachment_files": [{"key": "files/users/10/talent_verification/example/portfolio.pdf",
                "filename": "portfolio.pdf", "content_type": "application/pdf", "size": 12345, "sort": 0,
                "url": "https://files.example.invalid/portfolio.pdf?example=temporary-signed-url"}],
            "share_token": None, "share_url_path": None, "ocr_review_result": None,
            "submitted_at": "2026-10-23T06:00:00Z",
        }}}}},
    },
)
async def get_talent_verification_request_by_share_token(
    share_token: str,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    await require_file_user(db, user_id)
    verification_request = await _get_request_by_share_token_or_404(db, share_token)
    return _request_response(verification_request, viewer_id=user_id, shared_recipient=True)


@router.get(
    "/talent-verification-requests/{request_id}",
    response_model=TalentVerificationRequestResponse,
    openapi_extra={"summary": "재능 검증 요청 상세", "x-summary-kr": "재능 검증 요청 상세"},
)
async def get_talent_verification_request(
    request_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    return _request_response(await _get_request_or_404(db, request_id), viewer_id=int(user_data["user_id"]))


@router.post(
    "/talent-verification-requests/{request_id}/reviews",
    response_model=TalentVerificationRequestResponse,
    openapi_extra={"summary": "재능 검증 리뷰 제출", "x-summary-kr": "재능 검증 리뷰 제출"},
)
async def submit_talent_verification_review(
    request_id: int,
    request: TalentVerificationReviewRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    await ocr_processing.lock_request(db, request_id)
    verification_request = await _get_request_or_404(db, request_id)
    if verification_request.verification_type == "OFFICIAL" and verification_request.status in {"OCR_RETRY_PENDING", "OCR_FAILED"}:
        raise HTTPException(409, detail={"code": "OCR_TECHNICAL_REVIEW_REQUIRED", "content": "시스템 처리 문제는 일반 검증 의견으로 승인하거나 반려할 수 없습니다. 관리자에게 문의해 주세요."})
    if int(verification_request.requester_user_id) == user_id:
        raise HTTPException(status_code=403, detail={"code": "TALENT_VERIFICATION_SELF_REVIEW_NOT_ALLOWED", "content": "본인의 재능 검증 요청은 직접 검토할 수 없습니다."})
    if verification_request.status in {"APPROVED", "REJECTED", "CANCELLED", "EXPIRED"}:
        raise HTTPException(status_code=409, detail={"code": "TALENT_VERIFICATION_ALREADY_DECIDED", "content": "이미 최종 처리된 재능 검증 요청입니다."})

    review_result = await db.execute(
        select(TalentVerificationReview).where(
            TalentVerificationReview.verification_request_id == request_id,
            TalentVerificationReview.reviewer_user_id == user_id,
            TalentVerificationReview.deleted_at.is_(None),
        )
    )
    review = review_result.scalar_one_or_none()
    if review is None:
        review = TalentVerificationReview(
            verification_request_id=request_id,
            reviewer_user_id=user_id,
            decision=request.decision,
            review_comment=request.review_comment,
            endorsement_message=request.endorsement_message,
            submitted_at=datetime.utcnow(),
        )
        db.add(review)
    else:
        review.decision = request.decision
        review.review_comment = request.review_comment
        review.endorsement_message = request.endorsement_message
        review.submitted_at = datetime.utcnow()

    await db.flush()
    if request.decision == "APPROVE":
        await approve_talent_verification(db, verification_request=verification_request, review=review)
    elif request.decision == "REJECT":
        await reject_talent_verification(
            db,
            verification_request=verification_request,
            reason_note=request.review_comment,
        )
    else:
        await request_talent_verification_changes(db=db, verification_request=verification_request)

    await db.commit()
    return _request_response(await _get_request_or_404(db, request_id), viewer_id=int(user_data["user_id"]))


@router.post("/users/me/talent-verification-requests/{request_id}/cancel", response_model=TalentVerificationRequestResponse, tags=["talent verification"])
async def cancel_my_talent_verification(request_id: int, user_data: dict = Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)):
    await ocr_processing.cancel_request(db, request_id, int(user_data["user_id"]))
    await db.commit()
    return _request_response(await _get_request_or_404(db, request_id), viewer_id=int(user_data["user_id"]))
