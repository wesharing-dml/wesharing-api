from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class RuleChangeSignalLog(BaseModel):
    """DML -> APIND 룰 변경 signal 제출 원본/응답 이력."""

    __tablename__ = "rule_change_signal_logs"
    __table_args__ = (
        Index("idx_rule_change_signal_logs_space", "space_id"),
        Index("idx_rule_change_signal_logs_event", "dml_event_id"),
        Index("idx_rule_change_signal_logs_apind_space", "apind_space_id"),
        Index("idx_rule_change_signal_logs_status", "status"),
        Index("idx_rule_change_signal_logs_submitted_at", "submitted_at"),
    )

    space_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("spaces.id", ondelete="SET NULL"), nullable=True)
    apind_space_id: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="APIND/DML 외부 공간 식별자")
    dml_event_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("events.id", ondelete="SET NULL"), nullable=True)
    event_id: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="APIND signal payload event_id")
    approval_type: Mapped[str | None] = mapped_column(String(50), nullable=True)

    payload: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    trigger_context: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    apind_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    apind_response: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="SKIPPED", server_default="SKIPPED")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
