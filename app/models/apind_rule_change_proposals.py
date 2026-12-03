from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class ApindRuleChangeProposal(BaseModel):
    """APIND current 룰 변경 제안 캐시 및 결정 callback 상태."""

    __tablename__ = "apind_rule_change_proposals"
    __table_args__ = (
        UniqueConstraint("apind_proposal_id", name="uq_apind_rule_change_proposals_apind_id"),
        UniqueConstraint("dml_proposal_id", name="uq_apind_rule_change_proposals_dml_id"),
        Index("idx_apind_rule_change_proposals_space", "space_id"),
        Index("idx_apind_rule_change_proposals_status", "decision_status"),
        Index("idx_apind_rule_change_proposals_apind_space", "apind_space_id"),
    )

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id", ondelete="CASCADE"), nullable=False)
    apind_space_id: Mapped[str] = mapped_column(String(255), nullable=False, comment="APIND/DML 외부 공간 식별자(spaces.space_id)")
    apind_proposal_id: Mapped[str] = mapped_column(String(255), nullable=False, comment="APIND 룰 변경 제안 원본 ID")
    dml_proposal_id: Mapped[str] = mapped_column(String(320), nullable=False, comment="DML FE API에서 쓰는 apind-* proposal_id")

    proposal_status: Mapped[str] = mapped_column(String(50), nullable=False, default="PROPOSED", server_default="PROPOSED")
    decision_status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending", server_default="pending")
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    proposed_changes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    evidence_summary: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    raw_response: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)

    callback_status: Mapped[Optional[str]] = mapped_column(String(30), nullable=True, comment="PENDING | SYNCED | FAILED | SKIPPED")
    callback_retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    callback_last_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    callback_last_success_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    callback_last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    decided_by_user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    decision_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
