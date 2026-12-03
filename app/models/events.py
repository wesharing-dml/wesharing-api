"""
이벤트 제안(Event) 모델.
공간(Space)과 1:N, 제안자(organizer)는 User와 FK. 참여자는 EventParticipant로 1:N.
"""
from datetime import datetime
from typing import Optional, Dict, Any, TYPE_CHECKING
from sqlalchemy import String, Integer, ForeignKey, Text, Index, DateTime
from sqlalchemy.orm import mapped_column, Mapped, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel

if TYPE_CHECKING:
    from app.models.spaces import Space
    from app.models.users import User
    from app.models.event_deliberations import EventDeliberation
else:
    import app.models.spaces  # noqa: F401
    import app.models.users  # noqa: F401
    import app.models.event_deliberations  # noqa: F401


class Event(BaseModel):
    """이벤트 제안. 공간 1개에 대한 제안, 제안자 1명, 참여자 N명(추후)."""

    reservation_contact_snapshot: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    early_ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    __tablename__ = "events"
    __table_args__ = (
        Index("idx_events_space_id", "space_id"),
        Index("idx_events_proposer_id", "proposer_id"),
        Index("idx_events_activity_date", "activity_date"),
        Index("idx_events_activity_start_at", "activity_start_at"),
        Index("idx_events_activity_end_at", "activity_end_at"),
    )

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=False, index=True, comment="공간 ID")
    proposer_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="이벤트 제안자(주최) user id")

    # FE 이벤트 제안 화면 필드
    activity_date: Mapped[str] = mapped_column(String(10), nullable=False, comment="활동 일정 YYYY-MM-DD")
    activity_end_date: Mapped[Optional[str]] = mapped_column(String(10), nullable=True, comment="활동 종료일 YYYY-MM-DD")
    time_slots: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="시간대 선택 목록 e.g. [\"15:00~19:00\"]")
    start_time: Mapped[Optional[str]] = mapped_column(String(5), nullable=True, comment="시작 시각 HH:MM")
    end_time: Mapped[Optional[str]] = mapped_column(String(5), nullable=True, comment="종료 시각 HH:MM")
    activity_start_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, comment="이벤트 시작 시각 UTC")
    activity_end_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, comment="이벤트 종료 시각 UTC")
    title: Mapped[str] = mapped_column(String(500), nullable=False, comment="활동 제목")
    expected_participants: Mapped[int] = mapped_column(Integer, nullable=False, comment="예상 참여 인원")
    purpose: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="활동 설명/목적")
    categories: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="카테고리 목록 e.g. [\"바베큐 파티\", \"화기 사용\"]")
    participation_mode: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="커뮤니티 내부 | 초대 기반 | 공개모집 | 외부 방문자 있음")
    equipment_types: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="사용 장비 유형 목록")
    noise_level: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="조용함 | 일반 대화 | 음악 | 라이브 공연")
    food_policy: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="없음 | 간단한 다과 | 음식 조리")
    alcohol_policy: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="없음 | 제한적 음주 | 있음")
    special_requests: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="행사 목적 및 특별 요청")
    submitted_rule_snapshot: Mapped[Optional[dict]] = mapped_column(JSONB(none_as_null=True), nullable=True, comment="제출 당시 규칙·버전. 현재 공간 규칙 변경으로 덮어쓰지 않음")
    approved_operation_conditions: Mapped[Optional[dict]] = mapped_column(JSONB(none_as_null=True), nullable=True, comment="최종 승인 운영 조건. 실제 운영 결과와 분리")
    rule_submission_history: Mapped[Optional[list]] = mapped_column(JSONB(none_as_null=True), nullable=True, comment="조건 변경·명시적 재제출 이전의 신청 규칙 사본과 승인 조건. 기존 신청 이력 보관 정책 적용")

    # 이벤트 상태: risk_pending -> risk_completed / light_deliberation_required / need_deliberation / rejected
    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="risk_pending",
        index=True,
        comment="risk_pending | risk_completed | light_deliberation_required | need_deliberation | deliberation_requested | rejected | cancelled",
    )
    lifecycle_status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="PROPOSED",
        server_default="PROPOSED",
        index=True,
        comment=(
            "PROPOSED | UNDER_REVIEW | LIGHT_DELIBERATION_REQUIRED | GENERAL_DELIBERATION_REQUIRED | "
            "DELIBERATION_IN_PROGRESS | APPROVED | PAYMENT_PENDING | PAYMENT_IN_PROGRESS | PAYMENT_COMPLETED | EXPIRED_UNPAID | "
            "EVENT_IN_PROGRESS | EVENT_COMPLETED | CANCELLED | REJECTED | FAILED"
        ),
    )
    reservation_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="MEETING",
        server_default="MEETING",
        index=True,
        comment="MEETING | SPACE_ONLY. SPACE_ONLY is a private space reservation and is not publicly listed.",
    )

    # 외부 risk/assess API 응답 저장
    reservation_pricing_snapshot: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)

    risk_assess_result: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="POST /api/risk/assess 응답 전체")
    proposal_check_result: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="정책 규칙 일치/불일치 체크 결과")
    proposal_check_status: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="AUTO_PASS | LIGHT_DELIBERATION | GENERAL_DELIBERATION")
    mismatch_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0", comment="정책 체크 불일치 항목 수")

    space = relationship("Space", back_populates="events", foreign_keys=[space_id])
    proposer = relationship("User", back_populates="events_as_proposer", foreign_keys=[proposer_id])
    participants = relationship("EventParticipant", back_populates="event")
    reviews = relationship("EventReview", back_populates="event")
    payments = relationship("EventPayment", back_populates="event")
    deliberation = relationship("EventDeliberation", back_populates="event", uselist=False)
    calendar_entries = relationship("SpaceCalendarEntry", back_populates="event", cascade="all, delete-orphan")
