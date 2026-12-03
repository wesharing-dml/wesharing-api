from fastapi import APIRouter, HTTPException, Depends, Response
import logging
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.files import FileRequest, FileResponse, FileURLRequest
from ..config.db import get_async_db
from ..utils.file_util import S3FileUtil
from .users import get_user_from_token
from ..services.file_access_service import authorize_file, require_file_user, upload_parameters

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/files")


@router.post("", response_model=FileResponse, include_in_schema=False)
@router.post(
    "/", response_model=FileResponse, description="로그인이 필요합니다. 기존 응답 형식을 유지하며 본인 전용 경로에 업로드할 URL을 발급합니다. /api/files와 /api/files/는 307 리다이렉트 없이 동일하게 처리하며 인증·파일 권한 검사를 유지합니다."
)
async def upload_file(
    request: FileRequest,
    response: Response,
    db: AsyncSession = Depends(get_async_db),
    user_data: dict = Depends(get_user_from_token),
):
    """본인 네임스페이스에 업로드할 서명 URL을 발급한다."""
    user_id = int(user_data["user_id"])
    await require_file_user(db, user_id)
    file_name, file_type = upload_parameters(request.file_name, request.file_type)
    response.headers["Cache-Control"] = "no-store"
    try:
        file_key = S3FileUtil().generate_file_key(file_name, file_type, str(user_id))

        upload_url = S3FileUtil().generate_upload_presigned_url(file_key)

        return FileResponse(success=True, url=upload_url["presigned_url"])

    except Exception as e:
        logger.error("파일 업로드 URL 발급 실패: %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.post("/get_url/", response_model=FileResponse, include_in_schema=False)
@router.post(
    "/get_url",
    response_model=FileResponse,
    description="로그인 후 본인 파일 또는 공개 콘텐츠에 연결된 이미지만 조회합니다. 인증 실패 401, 열람 권한 없음 403. 검증·거래 증빙은 전용 API를 사용합니다. /api/files/get_url과 /api/files/get_url/는 307 리다이렉트 없이 동일하게 처리합니다.",
)
async def get_presigned_url(
    request: FileURLRequest,
    response: Response,
    db: AsyncSession = Depends(get_async_db),
    user_data: dict = Depends(get_user_from_token),
):
    user_id = int(user_data["user_id"])
    await require_file_user(db, user_id)
    key = await authorize_file(db, request.key, user_id)
    response.headers["Cache-Control"] = "no-store"
    try:
        presigned_url = S3FileUtil().generate_download_presigned_url(key)

        return FileResponse(success=True, url=presigned_url)

    except Exception as e:
        logger.error("파일 다운로드 URL 발급 실패: %s", type(e).__name__)
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")
