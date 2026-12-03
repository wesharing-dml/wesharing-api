from __future__ import annotations

from datetime import datetime
from typing import Optional, Dict, Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class EventLiveIssue(BaseModel):
    """이벤트 진행 중 실시간 이슈 제보."""

    __tablename__ = "event_live_issues"
    __table_args__ = (
        Index("idx_event_live_issues_event", "event_id"),
        Index("idx_event_live_issues_reporter", "reporter_user_id"),
        Index("idx_event_live_issues_status", "status"),
    )

    event_id: Mapped[int] = mapped_column(Integer, ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    reporter_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(30), nullable=False, comment="NOISE | TEMPERATURE | WIFI | SEAT | FOOD | ETC")
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="NEW", server_default="NEW", comment="NEW | IN_PROGRESS | RESOLVED")
    reported_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    metadata_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
