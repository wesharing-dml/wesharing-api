from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, Enum as SQLEnum, Index, DECIMAL, DateTime, Boolean
from sqlalchemy.orm import mapped_column, Mapped
from sqlalchemy.dialects.postgresql import JSONB
from datetime import datetime

from app.models import BaseModel
from app.schemas.endorsements import EndorsementType, EndorsementStatus


class Endorsement(BaseModel):
    """보증(Endorsement) 테이블"""

    __tablename__ = "endorsements"
    __table_args__ = (
        # 복합 인덱스
        Index("idx_endorsements_endorser", "endorser_id"),
        Index("idx_endorsements_endorsee", "endorsee_id"),
        Index("idx_endorsements_booking", "booking_id"),
        Index("idx_endorsements_type_status", "endorsement_type", "status"),
        Index("idx_endorsements_endorsee_status", "endorsee_id", "status"),
    )

    # 보증인과 피보증인
    endorser_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False, index=True, comment="보증인 ID"
    )
    endorsee_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=False, index=True, comment="피보증인 ID"
    )

    # 보증 유형
    endorsement_type: Mapped[EndorsementType] = mapped_column(
        SQLEnum(EndorsementType, name="endorsement_type"),
        nullable=False,
        comment="보증 유형 (PEER/CIVIC/TALENT)",
    )

    # 관련 정보
    booking_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("bookings.id"), nullable=True, comment="관련 예약 ID (PEER/CIVIC의 경우)"
    )
    talent_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("talents.id"), nullable=True, comment="관련 재능 ID (TALENT의 경우)"
    )

    # 상태 및 결과
    status: Mapped[EndorsementStatus] = mapped_column(
        SQLEnum(EndorsementStatus, name="endorsement_status"),
        nullable=False,
        default=EndorsementStatus.PENDING,
        comment="보증 상태",
    )

    # 보증 내용
    endorsement_message: Mapped[Optional[str]] = mapped_column(
        String(1000), nullable=True, comment="보증 메시지 (이유, 설명 등)"
    )

    # 보상 정보
    care_token_reward: Mapped[float] = mapped_column(
        DECIMAL(10, 2), nullable=False, default=20, comment="성공 시 받을 Care Token (기본 20)"
    )
    reward_issued: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, comment="보상 지급 여부"
    )
    reward_issued_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="보상 지급 일시"
    )

    # 평가 정보 (이벤트 종료 후)
    result_rating: Mapped[Optional[float]] = mapped_column(
        DECIMAL(3, 1), nullable=True, comment="이벤트 종료 후 평가 점수 (0-100)"
    )
    result_notes: Mapped[Optional[str]] = mapped_column(
        String(1000), nullable=True, comment="평가 노트 (문제 발생 시 기록)"
    )

    # 완료 일시
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="보증 완료(평가 완료) 일시"
    )

    # 메타데이터
    endorsement_metadata: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="기타 메타데이터")

    # 관계 설정은 relationships.py에서 수행
