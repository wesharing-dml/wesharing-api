import boto3
import uuid
from botocore.exceptions import ClientError
from datetime import datetime
from typing import Optional, Dict, Any, Union
import logging
from urllib.parse import unquote, urlsplit

from botocore.config import Config
from ..config.base_config import config

logger = logging.getLogger(__name__)

s3_config = Config(
    region_name=config.AWS_REGION,
    signature_version="s3v4",
    s3={"addressing_style": "virtual"},
)


class S3FileUtil:
    """S3 파일 업로드/다운로드 유틸리티"""

    def __init__(self):
        self.s3_client = boto3.client("s3", config=s3_config)
        self.bucket_name = config.AWS_S3_BUCKET_NAME

    def managed_url_key(self, value: str) -> Optional[str]:
        """Resolve only this bucket's S3 URLs, never arbitrary remote URLs."""
        try:
            parsed = urlsplit(value)
            hosts = {f"{self.bucket_name}.s3.{config.AWS_REGION}.amazonaws.com", f"{self.bucket_name}.s3.amazonaws.com"}
            if parsed.scheme not in {"http", "https"} or parsed.hostname not in hosts or parsed.username or parsed.password or parsed.port not in (None, 80, 443):
                return None
            key = unquote(parsed.path.lstrip("/"))
            if not key or any(part in {"", ".", ".."} for part in key.split("/")) or "\\" in key or any(ord(c) < 32 or ord(c) == 127 for c in key):
                return None
            return key
        except ValueError:
            return None

    def public_file_url(self, value: str, expires_in: int = 43200) -> str:
        """Render an already-authorized media reference; this does not grant access."""
        if value.startswith(("http://", "https://")):
            key = self.managed_url_key(value)
            if key is None:
                return value
        else:
            key = value
        base = (getattr(config, "AWS_S3_PUBLIC_BASE_URL", None) or "").strip()
        if base:
            return f"{base.rstrip('/')}/{key.lstrip('/')}"
        return self.generate_download_presigned_url(key, expires_in=expires_in)

    def generate_file_key(self, filename: str, file_type: str = "misc", user_id: str = None) -> str:
        unique_id = str(uuid.uuid4())

        # 날짜별 폴더 구조
        date_prefix = datetime.utcnow().strftime("%Y%m%d")

        if user_id:
            file_key = f"files/users/{user_id}/{file_type}/{date_prefix}/{unique_id}/{filename}"
        else:
            file_key = f"files/{file_type}/{date_prefix}/{unique_id}/{filename}"

        return file_key

    def generate_upload_presigned_url(self, file_key: str, content_type: str = "application/octet-stream", expires_in: int = 3600) -> Dict[str, Any]:
        try:
            response = self.s3_client.generate_presigned_url("put_object", Params={"Bucket": self.bucket_name, "Key": file_key}, ExpiresIn=expires_in)

            return {"presigned_url": response, "file_key": file_key, "bucket_name": self.bucket_name, "expires_in": expires_in}

        except ClientError as e:
            logger.error(f"S3 upload presigned URL 생성 실패: {e}")
            raise Exception(f"Pre-signed URL 생성에 실패했습니다: {str(e)}")

    def generate_download_presigned_url(self, file_key: str, expires_in: int = 3600, filename: Optional[str] = None) -> str:
        try:
            params = {"Bucket": self.bucket_name, "Key": file_key}

            # 파일명이 지정된 경우 Content-Disposition 헤더 추가
            # if filename:
            #    params["ResponseContentDisposition"] = f'attachment; filename="{filename}"'

            response = self.s3_client.generate_presigned_url("get_object", Params=params, ExpiresIn=expires_in)

            return response

        except ClientError as e:
            logger.error(f"S3 download presigned URL 생성 실패: {e}")
            raise Exception(f"다운로드 URL 생성에 실패했습니다: {str(e)}")

    def get_object(self, file_key: str) -> Dict[str, Any]:
        """비공개 S3 객체를 서버 측에서 읽는다. 외부 URL을 생성하지 않는다."""
        return self.s3_client.get_object(Bucket=self.bucket_name, Key=file_key)

    def check_file_exists(self, file_key: str) -> bool:
        """S3에서 파일 존재 여부 확인"""
        try:
            self.s3_client.head_object(Bucket=self.bucket_name, Key=file_key)
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "404":
                return False
            else:
                logger.error(f"S3 파일 존재 확인 실패: {e}")
                raise Exception(f"파일 확인에 실패했습니다: {str(e)}")

    def get_file_metadata(self, file_key: str) -> Dict[str, Any]:
        """S3 파일 메타데이터 조회"""
        try:
            response = self.s3_client.head_object(Bucket=self.bucket_name, Key=file_key)
            return {
                "content_length": response.get("ContentLength"),
                "content_type": response.get("ContentType"),
                "last_modified": response.get("LastModified"),
                "etag": response.get("ETag"),
                "metadata": response.get("Metadata", {}),
            }
        except ClientError as e:
            logger.error(f"S3 파일 메타데이터 조회 실패: {e}")
            raise Exception(f"파일 메타데이터 조회에 실패했습니다: {str(e)}")

    def delete_file(self, file_key: str) -> bool:
        """S3에서 파일 삭제"""
        try:
            self.s3_client.delete_object(Bucket=self.bucket_name, Key=file_key)
            logger.info(f"S3 파일 삭제 완료: {file_key}")
            return True
        except ClientError as e:
            logger.error(f"S3 파일 삭제 실패: {e}")
            raise Exception(f"파일 삭제에 실패했습니다: {str(e)}")

    def upload_file_bytes(
        self,
        file_key: str,
        body: Union[bytes, bytearray],
        content_type: str = "application/octet-stream",
    ) -> Dict[str, Any]:
        """서버에서 S3로 파일 업로드. file_key와 접근용 URL 반환."""
        try:
            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=file_key,
                Body=body,
                ContentType=content_type,
            )
            base = getattr(config, "AWS_S3_PUBLIC_BASE_URL", None) or ""
            if base:
                url = f"{base.rstrip('/')}/{file_key}"
            else:
                url = f"https://{self.bucket_name}.s3.ap-northeast-2.amazonaws.com/{file_key}"
            return {"file_key": file_key, "url": url}
        except ClientError as e:
            logger.error(f"S3 업로드 실패: {e}")
            raise Exception(f"파일 업로드에 실패했습니다: {str(e)}")
