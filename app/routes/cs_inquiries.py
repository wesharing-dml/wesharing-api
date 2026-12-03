from __future__ import annotations

from datetime import datetime
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config.base_config import config
from app.config.db import get_async_db
from app.constants.response_codes import ResponseCodes
from app.models.cs_inquiries import CSInquiry
from app.models.users import User
from app.routes.users import get_user_from_token
from app.schemas.cs_inquiries import (
    CS_INQUIRY_STATUS_VALUES,
    CS_INQUIRY_TYPE_VALUES,
    CSInquiryCategoryItem,
    CSInquiryCategoryListResponse,
    CSInquiryCreateRequest,
    CSInquiryCreateResponse,
    CSInquiryDeleteResponse,
    CSInquiryDetailResponse,
    CSInquiryItemResponse,
    CSInquiryListResponse,
    CSInquiryPatchRequest,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/cs/inquiries")


def _is_cs_admin(user_id: int) -> bool:
    return int(user_id) in set(config.CS_ADMIN_USER_IDS)


def _validate_inquiry_type(value: str | None) -> None:
    if value is None:
        return
    if value not in CS_INQUIRY_TYPE_VALUES:
        rc = ResponseCodes.CSInquiry.TYPE_INVALID
        raise HTTPException(status_code=400, detail={"code": rc.code, "content": rc.content})


def _validate_inquiry_status(value: str | None) -> None:
    if value is None:
        return
    if value not in CS_INQUIRY_STATUS_VALUES:
        rc = ResponseCodes.CSInquiry.STATUS_INVALID
        raise HTTPException(status_code=400, detail={"code": rc.code, "content": rc.content})


def _to_item(row: CSInquiry, writer_nickname_override: str | None = None) -> CSInquiryItemResponse:
    return CSInquiryItemResponse(
        id=row.id,
        inquiry_type=row.inquiry_type,
        title=row.title,
        content=row.content,
        writer_user_id=row.writer_user_id,
        writer_nickname=writer_nickname_override if writer_nickname_override is not None else getattr(row.writer, "nickname", None),
        inquiry_status=row.inquiry_status,
        cs_reply=row.cs_reply,
        replied_at=row.replied_at,
        replied_by_user_id=row.replied_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get(
    "/categories",
    response_model=CSInquiryCategoryListResponse,
    description="[문의하기] 문의 유형 목록 조회",
    openapi_extra={
        "summary": "[문의] 문의 유형 목록 조회",
        "x-summary-kr": "[문의] 문의 유형 목록 조회",
        "x-client-scope": "FE",
    },
)
async def list_cs_inquiry_categories(
    user_data: dict = Depends(get_user_from_token),  # noqa: ARG001
):
    try:
        items = [CSInquiryCategoryItem(value=value, label=value) for value in CS_INQUIRY_TYPE_VALUES]
        return CSInquiryCategoryListResponse(success=True, items=items)
    except HTTPException:
        raise
    except Exception:
        rc = ResponseCodes.CSInquiry.CATEGORIES_FETCH_FAILED
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.post(
    "",
    response_model=CSInquiryCreateResponse,
    description="[문의하기] 문의 등록",
    openapi_extra={
        "summary": "[문의] 문의 등록",
        "x-summary-kr": "[문의] 문의 등록",
        "x-client-scope": "FE",
    },
)
async def create_cs_inquiry(
    request: CSInquiryCreateRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    try:
        _validate_inquiry_type(request.inquiry_type)
        row = CSInquiry(
            inquiry_type=request.inquiry_type,
            title=request.title.strip(),
            content=request.content.strip(),
            writer_user_id=int(user_data["user_id"]),
            inquiry_status="RECEIVED",
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)

        writer_stmt = select(User.nickname).where(User.id == row.writer_user_id, User.deleted_at.is_(None))
        writer_result = await db.execute(writer_stmt)
        writer_nickname = writer_result.scalar_one_or_none()

        return CSInquiryCreateResponse(success=True, item=_to_item(row, writer_nickname_override=writer_nickname))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Customer inquiry operation failed")
        rc = ResponseCodes.CSInquiry.CREATE_FAILED
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/my",
    response_model=CSInquiryListResponse,
    description="[문의내역] 내 문의 전체 조회",
    openapi_extra={
        "summary": "[문의] 내 문의 전체 조회",
        "x-summary-kr": "[문의] 내 문의 전체 조회",
        "x-client-scope": "FE",
    },
)
async def list_my_cs_inquiries(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    inquiry_type: str | None = Query(None, description="문의 유형 필터"),
    inquiry_status: str | None = Query(None, description="문의 상태 필터"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    try:
        _validate_inquiry_type(inquiry_type)
        _validate_inquiry_status(inquiry_status)
        user_id = int(user_data["user_id"])

        conditions = [
            CSInquiry.writer_user_id == user_id,
            CSInquiry.deleted_at.is_(None),
        ]
        if inquiry_type:
            conditions.append(CSInquiry.inquiry_type == inquiry_type)
        if inquiry_status:
            conditions.append(CSInquiry.inquiry_status == inquiry_status)

        total_stmt = select(func.count()).select_from(CSInquiry).where(*conditions)
        total_result = await db.execute(total_stmt)
        total_count = int(total_result.scalar() or 0)

        stmt = (
            select(CSInquiry)
            .where(*conditions)
            .options(selectinload(CSInquiry.writer))
            .order_by(CSInquiry.created_at.desc(), CSInquiry.id.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await db.execute(stmt)
        items = [_to_item(row) for row in result.scalars().all()]
        return CSInquiryListResponse(
            success=True,
            items=items,
            total_count=total_count,
            limit=limit,
            offset=offset,
            inquiry_type=inquiry_type,
            inquiry_status=inquiry_status,
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Customer inquiry operation failed")
        rc = ResponseCodes.CSInquiry.LIST_FAILED
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/my/search",
    response_model=CSInquiryListResponse,
    description="[문의내역] 검색어로 내 문의 조회",
    openapi_extra={
        "summary": "[문의] 검색어로 내 문의 조회",
        "x-summary-kr": "[문의] 검색어로 내 문의 조회",
        "x-client-scope": "FE",
    },
)
async def search_my_cs_inquiries(
    q: str = Query(..., min_length=1, description="검색어(제목/내용)"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    inquiry_type: str | None = Query(None, description="문의 유형 필터"),
    inquiry_status: str | None = Query(None, description="문의 상태 필터"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    try:
        _validate_inquiry_type(inquiry_type)
        _validate_inquiry_status(inquiry_status)
        user_id = int(user_data["user_id"])
        keyword = q.strip()

        conditions = [
            CSInquiry.writer_user_id == user_id,
            CSInquiry.deleted_at.is_(None),
            or_(
                CSInquiry.title.ilike(f"%{keyword}%"),
                CSInquiry.content.ilike(f"%{keyword}%"),
            ),
        ]
        if inquiry_type:
            conditions.append(CSInquiry.inquiry_type == inquiry_type)
        if inquiry_status:
            conditions.append(CSInquiry.inquiry_status == inquiry_status)

        total_stmt = select(func.count()).select_from(CSInquiry).where(*conditions)
        total_result = await db.execute(total_stmt)
        total_count = int(total_result.scalar() or 0)

        stmt = (
            select(CSInquiry)
            .where(*conditions)
            .options(selectinload(CSInquiry.writer))
            .order_by(CSInquiry.created_at.desc(), CSInquiry.id.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await db.execute(stmt)
        items = [_to_item(row) for row in result.scalars().all()]
        return CSInquiryListResponse(
            success=True,
            items=items,
            total_count=total_count,
            limit=limit,
            offset=offset,
            keyword=keyword,
            inquiry_type=inquiry_type,
            inquiry_status=inquiry_status,
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Customer inquiry operation failed")
        rc = ResponseCodes.CSInquiry.SEARCH_FAILED
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.get(
    "/{inquiry_id}",
    response_model=CSInquiryDetailResponse,
    description="[문의내역] 문의 상세 조회",
    openapi_extra={
        "summary": "[문의] 문의 상세 조회",
        "x-summary-kr": "[문의] 문의 상세 조회",
        "x-client-scope": "FE",
    },
)
async def get_cs_inquiry_detail(
    inquiry_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    try:
        user_id = int(user_data["user_id"])
        stmt = (
            select(CSInquiry)
            .where(CSInquiry.id == inquiry_id, CSInquiry.deleted_at.is_(None))
            .options(selectinload(CSInquiry.writer))
        )
        result = await db.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            rc = ResponseCodes.CSInquiry.NOT_FOUND
            raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

        if row.writer_user_id != user_id and not _is_cs_admin(user_id):
            rc = ResponseCodes.CSInquiry.FORBIDDEN
            raise HTTPException(status_code=403, detail={"code": rc.code, "content": rc.content})

        return CSInquiryDetailResponse(success=True, item=_to_item(row))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Customer inquiry operation failed")
        rc = ResponseCodes.CSInquiry.DETAIL_FAILED
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.patch(
    "/{inquiry_id}",
    response_model=CSInquiryDetailResponse,
    description=(
        "[문의내역] 문의 수정/답변 처리\n"
        "- 작성자: inquiry_type/title/content 수정 가능\n"
        "- 관리자: inquiry_status/cs_reply 수정 가능"
    ),
    openapi_extra={
        "summary": "[문의] 문의 수정/답변 처리",
        "x-summary-kr": "[문의] 문의 수정/답변 처리",
        "x-client-scope": "FE",
    },
)
async def patch_cs_inquiry(
    inquiry_id: int,
    request: CSInquiryPatchRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    try:
        user_id = int(user_data["user_id"])
        is_admin = _is_cs_admin(user_id)
        _validate_inquiry_type(request.inquiry_type)
        _validate_inquiry_status(request.inquiry_status)

        stmt = (
            select(CSInquiry)
            .where(CSInquiry.id == inquiry_id, CSInquiry.deleted_at.is_(None))
            .options(selectinload(CSInquiry.writer))
        )
        result = await db.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            rc = ResponseCodes.CSInquiry.NOT_FOUND
            raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

        if row.writer_user_id != user_id and not is_admin:
            rc = ResponseCodes.CSInquiry.FORBIDDEN
            raise HTTPException(status_code=403, detail={"code": rc.code, "content": rc.content})

        if request.inquiry_type is not None or request.title is not None or request.content is not None:
            if row.writer_user_id != user_id and not is_admin:
                rc = ResponseCodes.CSInquiry.FORBIDDEN
                raise HTTPException(status_code=403, detail={"code": rc.code, "content": rc.content})
            if request.inquiry_type is not None:
                row.inquiry_type = request.inquiry_type
            if request.title is not None:
                row.title = request.title.strip()
            if request.content is not None:
                row.content = request.content.strip()

        if request.inquiry_status is not None or request.cs_reply is not None:
            if not is_admin:
                rc = ResponseCodes.CSInquiry.ADMIN_ONLY
                raise HTTPException(status_code=403, detail={"code": rc.code, "content": rc.content})
            if request.inquiry_status is not None:
                row.inquiry_status = request.inquiry_status
            if request.cs_reply is not None:
                row.cs_reply = request.cs_reply.strip()
                row.replied_at = datetime.utcnow()
                row.replied_by_user_id = user_id

        await db.commit()
        await db.refresh(row)
        if row.writer is None:
            writer_stmt = select(User).where(User.id == row.writer_user_id, User.deleted_at.is_(None))
            writer_result = await db.execute(writer_stmt)
            row.writer = writer_result.scalar_one_or_none()
        return CSInquiryDetailResponse(success=True, item=_to_item(row))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Customer inquiry operation failed")
        rc = ResponseCodes.CSInquiry.PATCH_FAILED
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})


@router.delete(
    "/{inquiry_id}",
    response_model=CSInquiryDeleteResponse,
    description="[문의내역] 문의 삭제 (관리자 전용)",
    openapi_extra={
        "summary": "[문의] 문의 삭제 (관리자 전용)",
        "x-summary-kr": "[문의] 문의 삭제 (관리자 전용)",
        "x-admin-only": True,
        "x-client-scope": "FE",
    },
)
async def delete_cs_inquiry(
    inquiry_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    try:
        user_id = int(user_data["user_id"])
        if not _is_cs_admin(user_id):
            rc = ResponseCodes.CSInquiry.ADMIN_ONLY
            raise HTTPException(status_code=403, detail={"code": rc.code, "content": rc.content})

        stmt = select(CSInquiry).where(CSInquiry.id == inquiry_id, CSInquiry.deleted_at.is_(None))
        result = await db.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            rc = ResponseCodes.CSInquiry.NOT_FOUND
            raise HTTPException(status_code=404, detail={"code": rc.code, "content": rc.content})

        row.deleted_at = datetime.utcnow()
        await db.commit()
        return CSInquiryDeleteResponse(success=True, inquiry_id=inquiry_id)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Customer inquiry operation failed")
        rc = ResponseCodes.CSInquiry.DELETE_FAILED
        raise HTTPException(status_code=500, detail={"code": rc.code, "content": rc.content})
