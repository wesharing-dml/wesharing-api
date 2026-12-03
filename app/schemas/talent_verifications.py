from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.verification_common import normalize_verification_type


TalentVerificationType = Literal["OFFICIAL", "RELATION_BASED"]
TalentVerificationStatus = Literal["REQUESTED", "IN_REVIEW", "APPROVED", "REJECTED", "CANCELLED", "EXPIRED", "OCR_RETRY_PENDING", "OCR_FAILED"]
TalentVerificationDecision = Literal["APPROVE", "REJECT", "REQUEST_CHANGES"]


class TalentVerificationRequestCreate(BaseModel):
    verification_type: TalentVerificationType = Field(
        ...,
        description=(
            "검증자 유형. OFFICIAL=공식 검증자, RELATION_BASED=관계 기반 검증. "
            "클라이언트 호환을 위해 official, relation_based 같은 소문자 alias도 허용합니다."
        ),
    )
    talent_category: str | None = Field(None, description="재능 카테고리. 예: 기술/수리, 디지털/IT")
    talent_name: str = Field(..., min_length=1, max_length=200, description="검증받을 재능명 또는 직접 입력값")
    user_talent_id: int | None = Field(None, description="이미 등록된 사용자 재능 ID")
    talent_id: int | None = Field(None, description="재능 마스터 ID")
    portfolio_urls: list[str] = Field(default_factory=list, max_length=5, description="관계 기반 검증용 포트폴리오 URL 목록. 최대 5개. 파일과 함께 제출하거나 URL만 제출 가능")
    request_note: str | None = Field(None, max_length=1000, description="요청자 메모")

    @field_validator("verification_type", mode="before")
    @classmethod
    def normalize_type(cls, value):
        return normalize_verification_type(value)


class TalentVerificationAttachmentResponse(BaseModel):
    key: str
    url: str | None = None
    filename: str | None = None
    content_type: str | None = None
    size: int | None = None
    sort: int = 0


class TalentVerificationReviewRequest(BaseModel):
    decision: TalentVerificationDecision = Field(..., description="검증 결정. APPROVE=승인, REJECT=반려, REQUEST_CHANGES=보완 요청")
    review_comment: str | None = Field(None, max_length=1000, description="검증 의견")
    endorsement_message: str | None = Field(None, max_length=500, description="관계 기반 검증 보증 메시지")


class TalentVerificationReviewResponse(BaseModel):
    id: int
    verification_request_id: int
    reviewer_user_id: int
    reviewer_name: str | None = None
    decision: str
    review_comment: str | None = None
    endorsement_message: str | None = None
    submitted_at: datetime
    created_at: datetime | None = None
    updated_at: datetime | None = None


class TalentVerificationRequestResponse(BaseModel):
    id: int
    requester_user_id: int
    requester_name: str | None = None
    user_talent_id: int | None = None
    talent_id: int | None = None
    talent_category: str | None = None
    talent_name: str
    verification_type: str
    verification_type_label: str
    status: str
    status_label: str
    attachment_files: list[TalentVerificationAttachmentResponse] = Field(default_factory=list, description="신청자와 공유 토큰으로 진입한 로그인 관계 기반 수신자가 열람 가능. 숫자 ID만으로 조회한 타인·취소/만료 요청의 수신자에게는 빈 목록. 공식 검증 자료는 신청자 전용. URL은 조회 시 재발급하며 5분간 유효합니다.")
    ocr_review_result: dict | None = Field(
        None,
        description="본인만 열람 가능한 OFFICIAL 검증 OCR 자동심사 결과. 타인에게는 null.",
    )
    ocr_processing_state: dict | None = Field(None, description="본인 전용 비민감 OCR 상태·시도 이력")
    ocr_next_attempt_at: datetime | None = None
    processing_message: str | None = None
    portfolio_urls: list[str] = Field(default_factory=list)
    request_note: str | None = None
    share_token: str | None = None
    share_url_path: str | None = None
    deep_link: str | None = Field(None, description="앱 커스텀 스킴 링크. 예: wesharing://talent/{request_id}")
    universal_link: str | None = Field(None, description="Universal/App Link 웹 링크. 예: https://wesharing.co.kr/talent/{request_id}")
    open_link: str | None = Field(None, description="브라우저/카카오톡 fallback용 앱 열기 링크. 예: https://wesharing.co.kr/open/talent/{request_id}")
    submitted_at: datetime
    decided_at: datetime | None = None
    reviews: list[TalentVerificationReviewResponse] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class TalentVerificationRequestListResponse(BaseModel):
    items: list[TalentVerificationRequestResponse] = Field(default_factory=list)
    total_count: int = 0


class TalentVerificationMetaResponse(BaseModel):
    verification_types: list[dict[str, str]]
    talent_categories: list[dict[str, str]]
    decision_values: list[dict[str, str]]
    allowed_file_types: list[str]
    max_file_size_mb: int
    max_file_count: int
    max_portfolio_url_count: int
    accepted_documents: list[dict[str, object]] = Field(
        default_factory=list,
        description="재능 공식 검증 OCR 자동심사 인정 문서 기준",
    )
    ocr_extraction_fields: list[dict[str, object]] = Field(
        default_factory=list,
        description="재능 공식 검증 OCR 자동심사 최소 추출 필드",
    )
    ocr_approval_criteria: list[dict[str, str]] = Field(
        default_factory=list,
        description="재능 공식 검증 OCR 자동심사 Approved 판정 기준",
    )
    official_ocr_policy: dict[str, object] | None = Field(
        None,
        description="재능 공식 검증 OCR 자동심사 정책 안내",
    )
