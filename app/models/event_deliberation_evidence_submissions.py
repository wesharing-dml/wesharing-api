from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class EventDeliberationEvidenceSubmission(BaseModel):
    __tablename__ = "event_deliberation_evidence_submissions"
    __table_args__ = (
        UniqueConstraint("deliberation_id", "submitter_user_id", name="uq_event_delib_evidence_delib_submitter"),
        Index("idx_event_delib_evidence_deliberation", "deliberation_id"),
        Index("idx_event_delib_evidence_submitter", "submitter_user_id"),
        Index("idx_event_delib_evidence_status", "status"),
    )

    deliberation_id: Mapped[int] = mapped_column(Integer, ForeignKey("event_deliberations.id", ondelete="CASCADE"), nullable=False)
    submitter_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="SUBMITTED",
        server_default="SUBMITTED",
        comment="SUBMITTED",
    )
    image_keys: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="추가 증빙 이미지 파일 key 목록")
    action_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="전달한 조치 내용 / 추가 설명")
    requested_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="증빙 요청 기준 시각")
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="증빙 제출 시각")
