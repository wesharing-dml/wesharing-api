from __future__ import annotations

from sqlalchemy import Integer, ForeignKey, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class EventDeliberationPeerGroup(BaseModel):
    __tablename__ = "event_deliberation_peer_groups"
    __table_args__ = (
        UniqueConstraint("deliberation_id", "peer_group_id", name="uq_event_delib_peer_groups_delib_group"),
        Index("idx_event_delib_peer_groups_deliberation_id", "deliberation_id"),
        Index("idx_event_delib_peer_groups_peer_group_id", "peer_group_id"),
    )

    deliberation_id: Mapped[int] = mapped_column(Integer, ForeignKey("event_deliberations.id", ondelete="CASCADE"), nullable=False)
    peer_group_id: Mapped[int] = mapped_column(Integer, ForeignKey("peer_groups.id", ondelete="CASCADE"), nullable=False)
