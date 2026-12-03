from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, DECIMAL
from sqlalchemy.orm import relationship, mapped_column, Mapped
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel


class Payment(BaseModel):
    """결제 테이블 모델 - Payment System v3"""

    __tablename__ = "payments"

    booking_id: Mapped[int] = mapped_column(Integer, ForeignKey("bookings.id"), nullable=False, comment="예약 ID")
    payment_code: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True, comment="PG사 결제 ID")
    payment_type: Mapped[str] = mapped_column(String(50), default="FREE", comment="결제 유형")
    payment_status: Mapped[str] = mapped_column(String(50), default="PENDING", comment="결제 상태 (PENDING/COMPLETED/FAILED/CANCELLED/REFUNDED)")

    # 기본 금액
    base_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), default=0, comment="기본 금액 (Base Price)")

    # 할인 (Level 기반 고정 할인: 0%, 2%, 3%) - 분석용 컬럼
    user_level: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="사용자 레벨 (1: Newcomer/2: Active/3: Pillar)")
    level_discount_rate: Mapped[float] = mapped_column(DECIMAL(5, 2), default=0, comment="레벨 할인율 (0%/2%/3%)")
    level_discount_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), default=0, comment="레벨 할인액")

    # 위험도 기반 추가 비용 - 분석용 컬럼
    risk_class: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, comment="리스크 등급 (LOW/MEDIUM/HIGH)")
    risk_surcharge_rate: Mapped[float] = mapped_column(DECIMAL(5, 2), default=0, comment="리스크 추가 비율 (0%/2%/5-10%)")
    risk_surcharge_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), default=0, comment="리스크 추가 비용")

    # 플랫폼 수수료 - 분석용 컬럼
    platform_fee_rate: Mapped[float] = mapped_column(DECIMAL(5, 2), default=10, comment="플랫폼 수수료 비율 (%)")
    platform_fee_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), default=0, comment="플랫폼 수수료")

    # 커뮤니티 기여금 - 분석용 컬럼
    community_contribution_rate: Mapped[float] = mapped_column(DECIMAL(5, 2), default=4, comment="커뮤니티 기여금 비율 (%)")
    community_contribution_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), default=0, comment="커뮤니티 기여금")

    # 최종 금액
    final_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), default=0, comment="최종 결제 금액")

    # API 응답용 JSONB (위 컬럼들과 자동 동기화)
    additional_fees: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="결제 상세 내역 (JSON, API 응답용)")

    # 기타
    deposit_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), default=0, comment="보증금")

    # 하위 호환성 (community_contribution_amount와 동일한 값 저장)
    civic_seed_contribution: Mapped[float] = mapped_column(DECIMAL(10, 2), default=0, comment="시빅시드 기여금 (deprecated, community_contribution_amount와 동일)")

    @property
    def payment_breakdown(self) -> dict:
        """
        개별 컬럼 데이터를 JSON 형태로 반환 (API 응답용)
        additional_fees가 없으면 컬럼 기반으로 자동 생성
        """
        if self.additional_fees:
            return self.additional_fees

        return {
            "base_amount": float(self.base_amount),
            "level_discount": {
                "level": self.user_level,
                "rate": float(self.level_discount_rate),
                "amount": -float(self.level_discount_amount),  # 할인은 마이너스
            },
            "platform_fee": {
                "rate": float(self.platform_fee_rate),
                "amount": float(self.platform_fee_amount),
            },
            "community_contribution": {
                "rate": float(self.community_contribution_rate),
                "amount": float(self.community_contribution_amount),
            },
            "risk_surcharge": {
                "class": self.risk_class,
                "rate": float(self.risk_surcharge_rate),
                "amount": float(self.risk_surcharge_amount),
            },
            "deposit": float(self.deposit_amount),
            "final_amount": float(self.final_amount),
        }

    def sync_additional_fees(self) -> None:
        """
        개별 컬럼 데이터를 additional_fees JSONB에 동기화
        MCP가 Payment 생성 후 이 메서드를 호출하여 동기화
        """
        self.additional_fees = self.payment_breakdown

    # 관계 설정
    # booking relationship은 relationships.py에서 설정