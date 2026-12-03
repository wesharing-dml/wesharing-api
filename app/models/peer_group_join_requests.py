from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class PeerGroupJoinRequest(BaseModel):
    __tablename__ = "peer_group_join_requests"
    __table_args__ = (
        Index("idx_pg_join_requests_peer_group", "peer_group_id"),
        Index("idx_pg_join_requests_user", "user_id"),
        Index("idx_pg_join_requests_status", "status"),
    )

    peer_group_id: Mapped[int] = mapped_column(Integer, ForeignKey("peer_groups.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING", server_default="PENDING")
    request_type: Mapped[str] = mapped_column(String(30), nullable=False, default="JOIN_REQUEST", server_default="JOIN_REQUEST")
    requested_role: Mapped[str] = mapped_column(String(30), nullable=False, default="MEMBER", server_default="MEMBER")
    invited_by_user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    motivation: Mapped[str | None] = mapped_column(Text, nullable=True)
    skills: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by_user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
