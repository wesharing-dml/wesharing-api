from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Integer, ForeignKey, String, DateTime, UniqueConstraint, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class EventDeliberationPeerOpinion(BaseModel):
    __tablename__ = "event_deliberation_peer_opinions"
    __table_args__ = (
        UniqueConstraint("deliberation_id", "peer_user_id", name="uq_event_delib_peer_opinions_delib_user"),
        Index("idx_event_delib_peer_opinions_delib_status", "deliberation_id", "status"),
        Index("idx_event_delib_peer_opinions_user_id", "peer_user_id"),
    )

    deliberation_id: Mapped[int] = mapped_column(Integer, ForeignKey("event_deliberations.id", ondelete="CASCADE"), nullable=False)
    peer_group_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("peer_groups.id", ondelete="SET NULL"), nullable=True)
    peer_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="DRAFT", server_default="DRAFT")
    draft_payload: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    submitted_payload: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
