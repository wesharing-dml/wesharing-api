from __future__ import annotations

from datetime import datetime
from typing import Optional, Dict, Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class EventAttendanceLog(BaseModel):
    """이벤트 입장/체크아웃 로그."""

    __tablename__ = "event_attendance_logs"
    __table_args__ = (
        Index("idx_event_attendance_event", "event_id"),
        Index("idx_event_attendance_user", "user_id"),
        Index("idx_event_attendance_status", "status"),
    )

    event_id: Mapped[int] = mapped_column(Integer, ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    event_participant_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("event_participants.id", ondelete="SET NULL"), nullable=True)
    source: Mapped[str] = mapped_column(String(30), nullable=False, default="QR", server_default="QR")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="CHECKED_IN", server_default="CHECKED_IN")
    checked_in_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    checked_out_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    metadata_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
