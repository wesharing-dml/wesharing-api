from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import quote

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.config.base_config import config
from app.config.db import get_async_db
from app.constants.response_codes import ResponseCodes
from app.models.manual_download_audit_logs import ManualDownloadAuditLog
from app.routes.users import get_user_from_token
from app.schemas.manuals import ManualListResponse
from app.utils.file_util import S3FileUtil

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/manuals")

_MANUAL_LIST_SQL = text(
    """
    SELECT id, version, memo, original_filename, content_type, file_size, created_at, updated_at
    FROM admin_manual_documents
    WHERE deleted_at IS NULL
      AND status = 'ACTIVE'
    ORDER BY created_at DESC, id DESC
    """
)

_MANUAL_DOWNLOAD_SQL = text(
    """
    SELECT id, original_filename, storage_key, content_type
    FROM admin_manual_documents
    WHERE id = :manual_id
      AND deleted_at IS NULL
      AND status = 'ACTIVE'
    """
)


def _error_response(status_code: int, code, *, manual_id: int | None = None) -> JSONResponse:
    payload = {"success": False, "code": code.code, "content": code.content}
    if manual_id is not None:
        payload["manual_id"] = manual_id
    return JSONResponse(status_code=status_code, content=payload)


async def _record_download_audit(
    db: AsyncSession,
    *,
    user_id: int,
    manual_id: int,
    outcome: str,
    error_code: str | None = None,
) -> None:
    """다운로드 결과를 별도 append-only 테이블에 기록한다."""
    db.add(
        ManualDownloadAuditLog(
            user_id=user_id,
            manual_id=manual_id,
            outcome=outcome,
            error_code=error_code,
        )
    )
    try:
        await db.commit()
    except SQLAlchemyError:
        await db.rollback()
        # 파일 자체는 정상일 수 있으므로 감사 로그 장애로 다운로드를 막지는 않는다.
        logger.exception(
            "Manual download audit write failed user_id=%s manual_id=%s outcome=%s",
            user_id,
            manual_id,
            outcome,
        )


def _is_allowed_manual_storage_key(storage_key: str | None) -> bool:
    normalized_key = (storage_key or "").strip().lstrip("/")
    prefix = config.ADMIN_MANUAL_S3_PREFIX
    return bool(prefix and normalized_key.startswith(f"{prefix}/"))


def _content_disposition(filename: str) -> str:
    """RFC 5987 filename*로 한글 파일명을 안전하게 내려준다."""
    clean_name = filename.replace("\r", "").replace("\n", "").replace('"', "").strip()
    if not clean_name:
        clean_name = "manual"

    suffix = Path(clean_name).suffix
    ascii_name = clean_name.encode("ascii", "ignore").decode("ascii").strip(" .")
    if not ascii_name:
        ascii_name = f"manual{suffix}" if suffix else "manual"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(clean_name)}"


async def _stream_s3_object(body) -> AsyncIterator[bytes]:
    try:
        while True:
            chunk = await run_in_threadpool(body.read, 1024 * 1024)
            if not chunk:
                break
            yield chunk
    finally:
        await run_in_threadpool(body.close)


@router.get(
    "",
    response_model=ManualListResponse,
    responses={500: {"description": "INTERNAL_SERVER_ERROR"}},
    summary="사용자 매뉴얼 목록 조회",
    description=(
        "로그인 사용자가 활성 매뉴얼의 공개 메타데이터만 조회합니다. "
        "storage_key, S3 URL, 업로더 정보는 반환하지 않습니다."
    ),
)
async def list_manuals(
    _user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    try:
        rows = (await db.execute(_MANUAL_LIST_SQL)).mappings().all()
    except SQLAlchemyError:
        logger.exception("Manual list query failed")
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "code": ResponseCodes.Common.SERVER_ERROR.code,
                "content": ResponseCodes.Common.SERVER_ERROR.content,
            },
        )

    items = [dict(row) for row in rows]
    return ManualListResponse(items=items, total_count=len(items))


@router.get(
    "/{manual_id}/download",
    response_class=StreamingResponse,
    summary="사용자 매뉴얼 다운로드",
    description=(
        "로그인 사용자가 활성 매뉴얼을 서버 중계로 다운로드합니다. "
        "presigned URL과 S3 경로는 응답에 노출하지 않습니다."
    ),
    responses={
        200: {
            "description": "매뉴얼 파일 attachment",
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        },
        404: {"description": "MANUAL_NOT_FOUND"},
        503: {"description": "MANUAL_STORAGE_UNAVAILABLE"},
    },
)
async def download_manual(
    manual_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])

    try:
        manual = (await db.execute(_MANUAL_DOWNLOAD_SQL, {"manual_id": manual_id})).mappings().first()
    except SQLAlchemyError:
        logger.exception("Manual metadata query failed manual_id=%s", manual_id)
        await _record_download_audit(
            db,
            user_id=user_id,
            manual_id=manual_id,
            outcome="STORAGE_UNAVAILABLE",
            error_code=ResponseCodes.Manual.STORAGE_UNAVAILABLE.code,
        )
        return _error_response(503, ResponseCodes.Manual.STORAGE_UNAVAILABLE, manual_id=manual_id)

    if manual is None:
        await _record_download_audit(
            db,
            user_id=user_id,
            manual_id=manual_id,
            outcome="NOT_FOUND",
            error_code=ResponseCodes.Manual.NOT_FOUND.code,
        )
        return _error_response(404, ResponseCodes.Manual.NOT_FOUND, manual_id=manual_id)

    storage_key = str(manual["storage_key"])
    if not _is_allowed_manual_storage_key(storage_key):
        logger.error("Manual storage key rejected manual_id=%s", manual_id)
        await _record_download_audit(
            db,
            user_id=user_id,
            manual_id=manual_id,
            outcome="STORAGE_UNAVAILABLE",
            error_code=ResponseCodes.Manual.STORAGE_UNAVAILABLE.code,
        )
        return _error_response(503, ResponseCodes.Manual.STORAGE_UNAVAILABLE, manual_id=manual_id)

    try:
        s3_object = await run_in_threadpool(S3FileUtil().get_object, storage_key)
    except (BotoCoreError, ClientError):
        logger.exception("Manual object read failed manual_id=%s", manual_id)
        await _record_download_audit(
            db,
            user_id=user_id,
            manual_id=manual_id,
            outcome="STORAGE_UNAVAILABLE",
            error_code=ResponseCodes.Manual.STORAGE_UNAVAILABLE.code,
        )
        return _error_response(503, ResponseCodes.Manual.STORAGE_UNAVAILABLE, manual_id=manual_id)

    await _record_download_audit(db, user_id=user_id, manual_id=manual_id, outcome="SUCCESS")

    headers = {
        "Content-Disposition": _content_disposition(str(manual["original_filename"])),
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Access-Control-Expose-Headers": "Content-Disposition, Content-Length",
    }
    content_length = s3_object.get("ContentLength")
    if content_length is not None:
        headers["Content-Length"] = str(content_length)

    return StreamingResponse(
        _stream_s3_object(s3_object["Body"]),
        media_type=s3_object.get("ContentType") or manual["content_type"] or "application/octet-stream",
        headers=headers,
    )
