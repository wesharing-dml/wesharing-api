from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class RuleChangeWorkflowLog(BaseModel):
    """룰 재조정 signal/current/proposal/decision/callback 단계별 append-only 이력."""

    __tablename__ = "rule_change_workflow_logs"
    __table_args__ = (
        Index("idx_rule_change_workflow_logs_space", "space_id"),
        Index("idx_rule_change_workflow_logs_event", "dml_event_id"),
        Index("idx_rule_change_workflow_logs_proposal", "dml_proposal_id"),
        Index("idx_rule_change_workflow_logs_apind_proposal", "apind_proposal_id"),
        Index("idx_rule_change_workflow_logs_step", "workflow_step"),
        Index("idx_rule_change_workflow_logs_status", "status"),
        Index("idx_rule_change_workflow_logs_occurred_at", "occurred_at"),
    )

    space_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("spaces.id", ondelete="SET NULL"), nullable=True)
    apind_space_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    dml_event_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("events.id", ondelete="SET NULL"), nullable=True)
    event_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    apind_proposal_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    dml_proposal_id: Mapped[str | None] = mapped_column(String(320), nullable=True)

    workflow_step: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    response: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
