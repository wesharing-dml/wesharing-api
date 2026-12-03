from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


TERM_TYPE_VALUES = (
    "EVENT_PAYMENT",
    "EVENT_PARTICIPATION",
    "BOOKING_CONDITIONAL",
    "CONTRACT_STANDARD",
)


class TermResponse(BaseModel):
    id: int
    revision_id: Optional[int] = None
    term_key: str = Field(..., description="클라이언트가 고정 식별자로 사용할 term key")
    locale: str = Field("ko", description="표시 언어 locale")
    term_type: str = Field(..., description="약관 묶음 종류")
    category: str = Field(..., description="세부 카테고리")
    title: str
    content: str
    is_required: bool
    sort_order: int
    metadata: Optional[Dict[str, Any]] = None

    class Config:
        from_attributes = True


class TermsListResponse(BaseModel):
    upcoming: List[Dict[str, Any]] = Field(default_factory=list, description="미시행 약관 변경 안내. 시행 전에는 동의를 강제하지 않습니다.")
    term_type: Optional[str] = None
    term_key: Optional[str] = None
    locale: str = "ko"
    items: List[TermResponse]


class RequiredConsentDocumentResponse(BaseModel):
    term_key: str
    revision_id: int = Field(..., description="사용자에게 표시한 버전. 동의 요청의 expected_revision_ids에 전달")
    title: str
    content: str = Field(..., description="팝업 전문 보기에 사용할 현재 시행 중인 문서 원문")
    version: Optional[str] = None
    effective_at: Optional[str] = None
    confirmation_type: str = Field(..., description="CONSENT 또는 NOTICE_ACKNOWLEDGEMENT")


class TermConsentStatusResponse(BaseModel):
    signup_pending: bool = Field(..., description="true이면 가입 동의·가입 완료 절차로 연결")
    required_consent_missing: bool = Field(..., description="기존 회원도 true이면 필수 약관 동의 팝업 표시")
    missing_term_keys: List[str]
    missing_profile_fields: List[str] = Field(default_factory=list)
    onboarding_complete: bool = False
    age_confirmation_required: bool
    age_over_14_confirmed_at: Optional[datetime] = None
    upcoming: List[Dict[str, Any]] = Field(..., description="미시행 개정 안내. 시행 전 필수 동의를 요청하지 않음")
    required_documents: List[RequiredConsentDocumentResponse] = Field(..., description="현재 시행 중인 필수 문서. missing_term_keys와 대조해 미동의 문서를 표시")


class TermConsentRequest(BaseModel):
    age_over_14_confirmed: Optional[bool] = Field(None, description="[필수] 만 14세 이상 자기 확인. 실제 연령 인증 결과가 아닙니다.")
    term_keys: List[str] = Field(..., min_length=1, description="동의할 현재 약관 키 목록")
    expected_revision_ids: Dict[str, int] = Field(default_factory=dict, description="화면에서 확인한 term_key별 revision ID. 불일치 시 409")
    consent_source: str = Field("settings", max_length=50, description="signup | terms_reconsent | settings | location_feature 등 동의 화면 출처")
    locale: str = Field("ko", max_length=10)


class TermConsentItemResponse(BaseModel):
    is_current_revision: Optional[bool] = None
    id: Optional[int] = None
    revision_id: Optional[int] = None
    term_key: str
    document_type: str
    document_version: str
    consent_source: str
    consented_at: datetime
    withdrawn_at: Optional[datetime] = None


class TermConsentListResponse(BaseModel):
    items: List[TermConsentItemResponse] = Field(default_factory=list)
