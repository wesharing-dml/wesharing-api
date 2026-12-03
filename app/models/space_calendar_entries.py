"""공간 점유 캘린더 엔트리.

예약은 Event 한 건으로 유지한다. 자정을 넘는 예약만 점유 엔트리를 날짜 단위로
나누어 저장하므로, 화면과 결제/환불 흐름은 하나의 event_id를 계속 사용한다.
"""
from datetime import datetime
from typing import Optional, TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import BaseModel

if not TYPE_CHECKING:
    import app.models.events  # noqa: F401
    import app.models.spaces  # noqa: F401
    import app.models.users  # noqa: F401


class SpaceCalendarEntry(BaseModel):
    __tablename__ = "space_calendar_entries"
    __table_args__ = (
        Index("ix_space_calendar_entries_space_active_window", "space_id", "is_active", "start_at", "end_at"),
        Index("ix_space_calendar_entries_event_id", "event_id"),
    )

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=False, index=True)
    event_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("events.id", ondelete="CASCADE"), nullable=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    entry_type: Mapped[str] = mapped_column(String(20), nullable=False, comment="BOOKING | OWNER_BLOCK | HOLIDAY")
    start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC naive inclusive start")
    end_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC naive exclusive end")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reference_code: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    space = relationship("Space", back_populates="calendar_entries")
    event = relationship("Event", back_populates="calendar_entries")
    created_by = relationship("User")
