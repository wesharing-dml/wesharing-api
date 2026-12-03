from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class BadgeCreateRequest(BaseModel):
    code: str = Field(..., description="배지 고유 코드")
    badge_name: str = Field(..., description="배지명")
    category: Optional[str] = Field(None, description="배지 카테고리")
    description: Optional[str] = Field(None, description="배지 설명")
    condition: Optional[Dict[str, Any]] = Field(None, description="획득 조건(JSON)")
    maintain_condition: Optional[Dict[str, Any]] = Field(None, description="유지 조건(JSON)")
    system_benefits: Optional[Dict[str, Any]] = Field(None, description="시스템 혜택(JSON)")
    governance_benefits: Optional[Dict[str, Any]] = Field(None, description="거버넌스 혜택(JSON)")
    image: Optional[str] = Field(None, description="아이콘 URL")
    is_active: bool = True


class BadgePatchRequest(BaseModel):
    badge_name: Optional[str] = None
    category: Optional[str] = None
    description: Optional[str] = None
    condition: Optional[Dict[str, Any]] = None
    maintain_condition: Optional[Dict[str, Any]] = None
    system_benefits: Optional[Dict[str, Any]] = None
    governance_benefits: Optional[Dict[str, Any]] = None
    image: Optional[str] = None
    is_active: Optional[bool] = None


class BadgeResponse(BaseModel):
    id: int
    code: str
    badge_name: str
    category: Optional[str] = None
    description: Optional[str] = None
    condition: Optional[Dict[str, Any]] = None
    maintain_condition: Optional[Dict[str, Any]] = None
    system_benefits: Optional[Dict[str, Any]] = None
    governance_benefits: Optional[Dict[str, Any]] = None
    image: Optional[str] = None
    is_active: bool = True

    class Config:
        from_attributes = True


class BadgeListResponse(BaseModel):
    items: List[BadgeResponse] = Field(default_factory=list)
    total_count: int = 0


class UserBadgeCardResponse(BaseModel):
    user_badge_id: int
    badge_id: int
    badge_code: str
    badge_name: str
    category: Optional[str] = None
    image: Optional[str] = None
    earned_at: Optional[str] = None
    is_visible_on_profile: bool = True
    status: str
    maintain_condition: Optional[Dict[str, Any]] = None
    evidence: Optional[Dict[str, Any]] = None
    system_benefits: Optional[Dict[str, Any]] = None
    governance_benefits: Optional[Dict[str, Any]] = None


class MyBadgeListResponse(BaseModel):
    total_earned_count: int = 0
    total_pending_count: int = Field(0, description="Deprecated. 과거 수락 대기 배지 수. 현재 배지는 자동 수락되어 일반적으로 0입니다.")
    items: List[UserBadgeCardResponse] = Field(default_factory=list)


class BadgeVisibilityPatchRequest(BaseModel):
    is_visible_on_profile: bool


class BadgeAcceptRequest(BaseModel):
    is_visible_on_profile: bool = Field(True, description="Deprecated. 과거 수락 후 프로필 표시 여부")


class BadgeRecalculateResponse(BaseModel):
    checked_user_id: int
    newly_awarded_codes: List[str] = Field(default_factory=list)
    awarded_total_count: int = 0


class BadgeFieldMappedItem(BaseModel):
    key: str = Field(..., description="원본 필드 키")
    label_ko: str = Field(..., description="한글 필드명")
    value: Optional[Any] = Field(None, description="현재 값(원본)")
    value_ko: Optional[str] = Field(None, description="현재 값의 한글 표시용 문자열")
    expected_value: Optional[Any] = Field(None, description="기대값(유지 조건용)")
    expected_value_ko: Optional[str] = Field(None, description="기대값의 한글 표시용 문자열")
    matched: Optional[bool] = Field(None, description="유지 조건 충족 여부")
    note: Optional[str] = Field(None, description="추가 설명")


class MyBadgeMaintainConditionResponse(BaseModel):
    badge_id: int
    badge_code: str
    badge_name: str
    maintain_condition_raw: Dict[str, Any] = Field(default_factory=dict, description="원본 유지조건(JSON)")
    maintain_condition_items: List[BadgeFieldMappedItem] = Field(
        default_factory=list,
        description="FE 표시용 매핑된 유지조건 리스트",
    )


class MyBadgeEvidenceResponse(BaseModel):
    badge_id: int
    badge_code: str
    badge_name: str
    evidence_raw: Dict[str, Any] = Field(default_factory=dict, description="원본 획득근거(JSON)")
    evidence_items: List[BadgeFieldMappedItem] = Field(
        default_factory=list,
        description="FE 표시용 매핑된 획득근거 리스트",
    )
