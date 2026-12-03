from pydantic import BaseModel, Field
from typing import Optional
from datetime import datetime


class PaymentBreakdown(BaseModel):
    """결제 상세 내역"""

    base_amount: float = Field(..., description="기본 금액")
    level_discount: dict = Field(..., description="레벨 할인 정보 (level, rate, amount)")
    platform_fee: dict = Field(..., description="플랫폼 수수료 정보 (rate, amount)")
    community_contribution: dict = Field(..., description="커뮤니티 기여금 정보 (rate, amount)")
    risk_surcharge: dict = Field(..., description="리스크 추가 비용 정보 (class, rate, amount)")
    deposit: float = Field(..., description="보증금")
    final_amount: float = Field(..., description="최종 결제 금액")


class PaymentResponse(BaseModel):
    """결제 응답 (조회용)"""

    id: int
    booking_id: int
    payment_code: Optional[str] = None
    payment_type: str

    # 기본 금액
    base_amount: float

    # 레벨 할인
    user_level: Optional[int] = None
    level_discount_rate: float
    level_discount_amount: float

    # 리스크 추가 비용
    risk_class: Optional[str] = None
    risk_surcharge_rate: float
    risk_surcharge_amount: float

    # 수수료
    platform_fee_rate: float
    platform_fee_amount: float

    # 커뮤니티 기여금
    community_contribution_rate: float
    community_contribution_amount: float

    # 최종 금액
    final_amount: float

    # 보증금
    deposit_amount: float

    # 추가 정보
    additional_fees: Optional[dict] = None

    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class PaymentCalculationResponse(BaseModel):
    """결제 금액 계산 응답"""

    booking_id: int
    user_level: int = Field(..., description="계산된 사용자 레벨 (1: Newcomer, 2: Active, 3: Pillar)")
    risk_class: str = Field(..., description="계산된 리스크 등급 (LOW/MEDIUM/HIGH)")

    base_amount: float
    level_discount_rate: float
    level_discount_amount: float
    risk_surcharge_rate: float
    risk_surcharge_amount: float
    platform_fee_rate: float
    platform_fee_amount: float
    community_contribution_rate: float
    community_contribution_amount: float
    deposit_amount: float
    final_amount: float
    payment_breakdown: PaymentBreakdown
