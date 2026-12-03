from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, Text, DateTime, func
from sqlalchemy.orm import relationship, mapped_column, Mapped
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel
from datetime import datetime


class BookingLog(BaseModel):
    """예약 로그 테이블 모델"""

    __tablename__ = "booking_logs"

    booking_id: Mapped[int] = mapped_column(Integer, ForeignKey("bookings.id"), nullable=False, comment="예약 ID")
    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=False, comment="공간 ID")
    deliberation_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("deliberations.id"), nullable=True, comment="숙의 ID")

    # 이벤트 정보
    event_type: Mapped[str] = mapped_column(String(100), nullable=False, comment="이벤트 타입")
    event_category: Mapped[str] = mapped_column(String(50), nullable=False, default="BOOKING", comment="이벤트 카테고리")

    # 액터 정보
    actor_type: Mapped[str] = mapped_column(String(50), nullable=False, comment="액터 타입")
    user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="사용자 ID")
    agent_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="에이전트 이름")

    # 이벤트 데이터
    event_data: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="이벤트 데이터")
    previous_state: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="이전 상태")
    new_state: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="새로운 상태")

    # 결과
    execution_result: Mapped[str] = mapped_column(String(50), default="SUCCESS", comment="실행 결과")
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="오류 메시지")
    error_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="오류 코드")
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, comment="발생 시각")

    # 추적용
    trace_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True, comment="추적 ID")
    parent_log_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("booking_logs.id"), nullable=True, comment="상위 로그 ID")
    correlation_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="연관 ID")

    # 관계 설정
    # booking, deliberation relationship은 relationships.py에서 설정
