from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, DateTime
from sqlalchemy.orm import relationship, mapped_column, Mapped
from sqlalchemy.dialects.postgresql import JSONB
from datetime import datetime

from app.models import BaseModel


class Contract(BaseModel):
    """계약서 테이블 모델"""

    __tablename__ = "contracts"

    booking_id: Mapped[int] = mapped_column(Integer, ForeignKey("bookings.id"), nullable=False, comment="예약 ID")
    contract_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True, comment="계약서 ID (C-2025-001)")
    contract_type: Mapped[str] = mapped_column(String(50), default="STANDARD", comment="계약서 유형 (STANDARD/CONDITIONAL/CIVIC_SEED)")
    contract_status: Mapped[str] = mapped_column(String(50), default="DRAFT", comment="계약서 상태")
    contract_terms: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="계약 조건")
    contract_term_ids: Mapped[Optional[list]] = mapped_column(
        JSONB,
        nullable=True,
        comment="terms 테이블 참조용 계약 term ID 목록 (계약 시점 스냅샷은 contract_terms 유지)",
    )
    contract_generated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="계약서 생성 시각")
    contract_signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="계약서 서명 시각")
    qr_access_code: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="QR 출입 코드")
    usage_guidelines: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="이용 가이드라인")
    emergency_contacts: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="비상 연락처")

    # 관계 설정
    # booking relationship은 relationships.py에서 설정