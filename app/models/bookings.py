from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, Text, Boolean, DECIMAL, DateTime, Index
from sqlalchemy.orm import relationship, mapped_column, Mapped
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel
from datetime import datetime


class Booking(BaseModel):
    """예약 테이블 모델"""

    __tablename__ = "bookings"
    __table_args__ = (
        # 복합 인덱스
        Index("idx_bookings_space_status", "space_id", "status"),
        Index("idx_bookings_space_datetime", "space_id", "start_datetime", "end_datetime"),
        Index("idx_bookings_user_status", "user_id", "status"),
    )

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=False, comment="공간 ID")
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, comment="예약 요청자 ID", index=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, comment="관련 채팅 세션 ID", index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=True, comment="예약 제목")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="예약 설명")
    start_datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, comment="시작 시간", index=True)
    end_datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, comment="종료 시간", index=True)
    expected_participants: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="예상 참여자 수")
    booking_code: Mapped[str] = mapped_column(String(80), nullable=True, comment="예약 코드", index=True)
    additional_info: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="예약 추가 정보 (예약 시 추가적인 정보들)")

    # 상태 관리
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="PENDING", comment="예약 상태", index=True)

    # 숙의 관련
    current_deliberation_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("deliberations.id"), nullable=True, comment="현재 진행 중인 숙의", index=True
    )
    deliberation_required: Mapped[bool] = mapped_column(Boolean, default=False, comment="집단 숙의 필요 여부")

    # ML 분석
    risk_score: Mapped[Optional[float]] = mapped_column(DECIMAL(5, 2), nullable=True, comment="리스크 점수")
    risk_factors: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="리스크 요소들")
    auto_suggestions: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="자동 제안사항")
    rule_matching_result: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="룰 매칭 결과")

    # 합의 결과
    final_agreement: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="최종 합의 조건")
    conditional_terms: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="조건부 허가 조건")
    conditional_term_ids: Mapped[Optional[list]] = mapped_column(
        JSONB,
        nullable=True,
        comment="terms 테이블 참조용 조건부 허가 term ID 목록 (원문 스냅샷은 conditional_terms 유지)",
    )

    payment_type: Mapped[str] = mapped_column(String(50), default="FREE", comment="계획된 결제 유형")
    base_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), default=0, comment="계획된 기본 금액")

    # 실행 정보
    actual_start_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="실제 시작 시간")
    actual_end_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="실제 종료 시간")
    actual_participants: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="실제 참여자 수")
    rule_violations: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="규칙 위반 사항")
    completion_rating: Mapped[Optional[float]] = mapped_column(DECIMAL(2, 1), nullable=True, comment="완료 평점")
    community_feedback: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="커뮤니티 피드백")

    # 예약 요약 정보 (통합)
    booking_summary: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True, comment="예약 요약 정보 (참여인원, 사용시간, 민원기록, 사용이력, 성과지표 등 다양한 데이터)"
    )

    deliberation_result: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="숙의 결과 (갈등 지점, 선택된 해결방안, 최종 결정)")

    # 관계 설정
    # deliberations relationship은 relationships.py에서 설정
    current_deliberation = relationship("Deliberation", foreign_keys=[current_deliberation_id])
    # booking_logs relationship은 relationships.py에서 설정
    # payment relationship은 relationships.py에서 설정
    # contract relationship은 relationships.py에서 설정
    # talent_contributions relationship은 relationships.py에서 설정
