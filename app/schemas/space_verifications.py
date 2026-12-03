from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.verification_common import normalize_verification_type


SpaceVerificationType = Literal["OFFICIAL", "RELATION_BASED"]
SpaceVerificationStatus = Literal["REQUESTED", "IN_REVIEW", "APPROVED", "REJECTED", "CANCELLED", "EXPIRED"]
SpaceVerificationDecision = Literal["APPROVE", "REJECT", "REQUEST_CHANGES"]


class SpaceVerificationRequestCreate(BaseModel):
    verification_type: SpaceVerificationType = Field(
        ...,
        description=(
            "검증자 유형. OFFICIAL=공식 검증자, RELATION_BASED=관계 기반 검증. "
            "클라이언트 호환을 위해 official, relation_based 같은 소문자 alias도 허용합니다."
        ),
    )
    request_note: str | None = Field(None, description="소유권 및 공간 관리 관련 요청 메모")

    @field_validator("verification_type", mode="before")
    @classmethod
    def normalize_type(cls, value):
        return normalize_verification_type(value)


class SpaceVerificationAttachmentResponse(BaseModel):
    key: str
    url: str | None = None
    filename: str | None = None
    content_type: str | None = None
    size: int | None = None
    sort: int = 0


class SpaceVerificationReviewRequest(BaseModel):
    decision: SpaceVerificationDecision = Field(..., description="검증 결정. APPROVE=승인, REJECT=반려, REQUEST_CHANGES=보완 요청")
    management_checks: dict[str, bool] = Field(
        default_factory=dict,
        description=(
            "공간 관리 여부 체크 항목. 권장 key: "
            "location_info_accurate, operating_status_verified, space_photo_verified"
        ),
        examples=[
            {
                "location_info_accurate": True,
                "operating_status_verified": True,
                "space_photo_verified": True,
            }
        ],
    )
    review_comment: str | None = Field(None, description="검증 의견")
    endorsement_opt_in: bool = Field(False, description="보증 선택 여부")


class SpaceVerificationReviewResponse(BaseModel):
    id: int
    verification_request_id: int
    reviewer_user_id: int
    reviewer_name: str | None = None
    decision: str
    management_checks: dict | None = None
    review_comment: str | None = None
    endorsement_opt_in: bool = False
    submitted_at: datetime
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SpaceVerificationRequestResponse(BaseModel):
    id: int
    space_id: int
    requester_user_id: int
    requester_name: str | None = None
    verification_type: str
    verification_type_label: str
    status: str
    status_label: str
    attachment_files: list[SpaceVerificationAttachmentResponse] = Field(default_factory=list, description="본인만 열람 가능. 타인의 관계 기반 검증에서는 빈 목록. URL은 조회 시 재발급하며 5분간 유효합니다.")
    ocr_review_result: dict | None = Field(None, description="본인만 열람 가능한 OFFICIAL 검증 OCR 자동심사 결과. 타인에게는 null.")
    request_note: str | None = None
    submitted_at: datetime
    expires_at: datetime | None = Field(None, description="검증 요청 만료 시각. submitted_at + 24시간")
    decided_at: datetime | None = None
    deep_link: str | None = Field(None, description="앱 커스텀 스킴 링크. 예: wesharing://space-verification/{request_id}")
    universal_link: str | None = Field(None, description="Universal/App Link 웹 링크. 예: https://wesharing.co.kr/space-verification/{request_id}")
    open_link: str | None = Field(None, description="브라우저/카카오톡 fallback용 앱 열기 링크. 예: https://wesharing.co.kr/open/space-verification/{request_id}")
    reviews: list[SpaceVerificationReviewResponse] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SpaceVerificationRequestListResponse(BaseModel):
    items: list[SpaceVerificationRequestResponse] = Field(default_factory=list)
    total_count: int = 0


class SpaceVerificationMetaResponse(BaseModel):
    verification_types: list[dict[str, str]]
    management_check_items: list[dict[str, str]]
    decision_values: list[dict[str, str]]
    allowed_file_types: list[str] = Field(default_factory=list)
    max_file_size_mb: int = 15
    official_auto_approval: bool = Field(True, description="OFFICIAL 검증은 OCR 자동심사 승인 조건을 충족한 경우에만 시스템 자동 승인됩니다.")
    official_ocr_policy: dict | None = Field(None, description="OFFICIAL OCR 자동심사 정책 및 설정 상태")
