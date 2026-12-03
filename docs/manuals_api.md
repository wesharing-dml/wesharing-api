# 사용자 매뉴얼 조회·다운로드 API

## 범위

- `GET /api/manuals`: 로그인한 사용자가 활성 매뉴얼의 안전한 메타데이터를 조회합니다.
- `GET /api/manuals/{manual_id}/download`: 비공개 S3 객체를 API 서버가 직접 읽어 attachment로 전달합니다.
- 업로드·수정·삭제는 Admin API의 책임이며 DML 사용자 API에는 포함하지 않습니다.

## 응답 보안

- 목록 응답에는 `storage_key`, S3 URL, presigned URL, 업로더 정보가 포함되지 않습니다.
- 다운로드는 `admin_manual_documents.deleted_at IS NULL AND status = 'ACTIVE'` 문서만 허용합니다.
- 객체 키는 `ADMIN_MANUAL_S3_PREFIX`(기본 `admin/manuals`) 하위만 허용합니다.
- 파일명은 `Content-Disposition`의 `filename*`(UTF-8)로 내려갑니다.
- 다운로드 시 `manual_download_audit_logs`에 사용자 ID, 매뉴얼 ID, 결과와 UTC 시각을 기록합니다.

## 환경 변수

```dotenv
AWS_REGION=ap-northeast-2
AWS_S3_BUCKET_NAME=<S3 버킷 이름>
ADMIN_MANUAL_S3_PREFIX=admin/manuals
```

`ENV_PROFILE`을 사용하는 로컬 실행은 `DEV_AWS_S3_BUCKET_NAME`, `STAGE_AWS_S3_BUCKET_NAME`처럼 기존 profile override 규칙도 사용할 수 있습니다.

## ECS task role 최소 권한

버킷을 public으로 설정하지 않고 API task role에 아래 범위만 부여합니다.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject"],
      "Resource": "arn:aws:s3:::${AWS_S3_BUCKET_NAME}/${ADMIN_MANUAL_S3_PREFIX}/*"
    }
  ]
}
```

SSE-KMS를 사용하는 버킷이면 동일 task role에 해당 KMS key의 `kms:Decrypt`도 추가합니다.

## 오류

| HTTP | code | 의미 |
| --- | --- | --- |
| 404 | `MANUAL_NOT_FOUND` | 문서가 없거나 비활성/삭제됨 |
| 503 | `MANUAL_STORAGE_UNAVAILABLE` | S3 객체 유실, 권한 오류 또는 S3 통신 실패 |
