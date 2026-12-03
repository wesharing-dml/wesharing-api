"""
이벤트 참여자(EventParticipant). Event : User = 1 : N.
"""
from typing import TYPE_CHECKING
from sqlalchemy import Boolean, Integer, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import mapped_column, Mapped, relationship

from app.models import BaseModel

if TYPE_CHECKING:
    from app.models.events import Event
    from app.models.users import User
else:
    import app.models.events  # noqa: F401
    import app.models.users  # noqa: F401


class EventParticipant(BaseModel):
    """이벤트 참여자. 한 이벤트에 여러 참여자(User) 1:N."""

    __tablename__ = "event_participants"
    __table_args__ = (
        Index("idx_event_participants_event_id", "event_id"),
        Index("idx_event_participants_user_id", "user_id"),
        UniqueConstraint("event_id", "user_id", name="uq_event_participants_event_user"),
    )

    event_id: Mapped[int] = mapped_column(Integer, ForeignKey("events.id"), nullable=False, index=True, comment="이벤트 ID")
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="참여자 user id")
    participant_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1", comment="신청 참여 인원")
    participant_message: Mapped[str | None] = mapped_column(Text, nullable=True, comment="주최자에게 전달하는 참여 메시지")
    agreed_rule_term_ids: Mapped[list | None] = mapped_column(JSONB, nullable=True, comment="동의한 이벤트/공간 수칙 term id 목록")
    agreed_event_policy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false", comment="이벤트 정책/취소 정책 동의 여부")
    application_status: Mapped[str] = mapped_column(String(30), nullable=False, default="APPLIED", server_default="APPLIED", index=True, comment="APPLIED | APPROVED | REJECTED | CANCELLED")
    applicant_contact_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True, comment="신청 시점 신청자 연락처/이름 snapshot")

    event = relationship("Event", back_populates="participants", foreign_keys=[event_id])
    user = relationship("User", back_populates="event_participations", foreign_keys=[user_id])
    payment = relationship("EventPayment", back_populates="participant", uselist=False)
