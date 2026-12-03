from __future__ import annotations

from sqlalchemy import Integer, ForeignKey, String, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import BaseModel


class PeerGroupMember(BaseModel):
    __tablename__ = "peer_group_members"
    __table_args__ = (
        UniqueConstraint("peer_group_id", "user_id", name="uq_peer_group_members_peer_group_user"),
        Index("idx_peer_group_members_peer_group_id", "peer_group_id"),
        Index("idx_peer_group_members_user_id", "user_id"),
    )

    peer_group_id: Mapped[int] = mapped_column(Integer, ForeignKey("peer_groups.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False, default="MEMBER", server_default="MEMBER")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE", server_default="ACTIVE")

    peer_group = relationship("PeerGroup", back_populates="members")
