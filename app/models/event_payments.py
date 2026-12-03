from typing import Optional, Dict, Any, TYPE_CHECKING

from sqlalchemy import Boolean, DECIMAL, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import BaseModel

if TYPE_CHECKING:
    from app.models.events import Event
    from app.models.event_participants import EventParticipant
    from app.models.users import User
else:
    import app.models.events  # noqa: F401
    import app.models.event_participants  # noqa: F401
    import app.models.users  # noqa: F401


class EventPayment(BaseModel):
    """이벤트 개최 결제 draft/서명/완료 상태를 관리하는 테이블."""

    __tablename__ = "event_payments"
    __table_args__ = (
        Index("idx_event_payments_event_user", "event_id", "user_id"),
        Index("idx_event_payments_status", "status"),
        UniqueConstraint("event_id", "user_id", name="uq_event_payments_event_user"),
    )

    event_id: Mapped[int] = mapped_column(Integer, ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    event_participant_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("event_participants.id", ondelete="CASCADE"),
        nullable=True,
        comment="레거시 참여자 결제 호환용 이벤트 참여자 ID",
    )
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    payment_reference: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True, comment="결제 참조 코드")
    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="DRAFT",
        comment="DRAFT | PAYMENT_CREATED | COMPLETED | FAILED | CANCELLED",
    )
    current_step: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="payment_review",
        comment="payment_review | operation_checklist | breakdown_review | covenant_signature | external_payment | payment_detail",
    )
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="KRW", comment="통화 코드")

    base_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), nullable=False, default=0, comment="러프 기본 금액")
    level_discount_rate: Mapped[float] = mapped_column(DECIMAL(5, 2), nullable=False, default=0, comment="레벨 할인율")
    level_discount_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), nullable=False, default=0, comment="레벨 할인 금액")
    risk_surcharge_rate: Mapped[float] = mapped_column(DECIMAL(5, 2), nullable=False, default=0, comment="리스크 추가요율")
    risk_surcharge_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), nullable=False, default=0, comment="리스크 추가요금")
    community_operation_fee_rate: Mapped[float] = mapped_column(DECIMAL(5, 2), nullable=False, default=14, comment="커뮤니티 운영비 요율")
    community_operation_fee_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), nullable=False, default=0, comment="커뮤니티 운영비")
    expected_credit_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), nullable=False, default=0, comment="예방 크레딧 placeholder")
    deposit_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), nullable=False, default=0, comment="보증금 placeholder")
    final_amount: Mapped[float] = mapped_column(DECIMAL(10, 2), nullable=False, default=0, comment="최종 결제 예상 금액")
    fee_breakdown: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="화면 표시용 결제 내역")

    self_assessment_credit_opt_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="self-assessment 크레딧 opt-in")
    peer_verification_credit_opt_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="peer 보증 크레딧 opt-in")
    operation_checks: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="운영 준비 점검 체크 결과")
    agreed_term_ids: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="동의한 term ID 목록")
    signature_file_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, comment="서명 이미지 파일 key")
    external_payment_code: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="외부 결제사 승인 코드")
    external_payment_payload: Mapped[Optional[Dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=True,
        comment="외부 결제사 연동 payload/응답 placeholder",
    )

    event = relationship("Event", back_populates="payments", foreign_keys=[event_id])
    participant = relationship("EventParticipant", back_populates="payment", foreign_keys=[event_participant_id])
    user = relationship("User", back_populates="event_payments", foreign_keys=[user_id])
