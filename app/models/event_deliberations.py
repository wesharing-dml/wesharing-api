from __future__ import annotations

from datetime import datetime
from typing import Optional, Dict, Any, TYPE_CHECKING

from sqlalchemy import Integer, ForeignKey, String, Text, DateTime, Float, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel

if TYPE_CHECKING:
    from app.models.events import Event
    from app.models.spaces import Space
    from app.models.users import User
else:
    import app.models.events  # noqa: F401
    import app.models.spaces  # noqa: F401
    import app.models.users  # noqa: F401


class EventDeliberation(BaseModel):
    __tablename__ = "event_deliberations"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_event_deliberations_event"),
        Index("idx_event_deliberations_space_status", "space_id", "status"),
        Index("idx_event_deliberations_proposer_status", "proposer_id", "status"),
    )

    event_id: Mapped[int] = mapped_column(Integer, ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id", ondelete="CASCADE"), nullable=False, index=True)
    proposer_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="REQUESTED",
        server_default="REQUESTED",
        comment=(
            "REQUESTED | IN_REVIEW | PROVIDER_DECISION_PENDING | PROPOSER_CONDITION_PENDING | "
            "REWORK_REQUIRED | COMPLETED | REJECTED | CANCELLED"
        ),
    )
    risk_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True, comment="이벤트 제안 당시 리스크 스코어")
    risk_class: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, comment="Low | Medium | High")
    proposal_content: Mapped[str] = mapped_column(Text, nullable=False, comment="이벤트 제안자가 작성한 숙의 제안 내용")
    requester_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="추가 메모")

    summary_title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, comment="숙의 제안서 제목")
    summary_payload: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="API&D 요약 응답")
    approval_context: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="조건부 승인/숙의 맥락")
    conflict_points: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="충돌/추가 확인 포인트")
    event_summary_snapshot: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="이벤트 요약 스냅샷")
    space_rule_summary: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="공간 규칙 요약")
    peer_group_snapshot: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="피어 그룹 스냅샷")

    peer_response_target_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    peer_response_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    requested_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="숙의 요청 시각")
    deadline_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="응답 마감 시각")
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="숙의 완료 시각")

    event = relationship("Event", back_populates="deliberation", foreign_keys=[event_id])
    space = relationship("Space", foreign_keys=[space_id])
    proposer = relationship("User", foreign_keys=[proposer_id])
