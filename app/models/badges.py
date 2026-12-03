from datetime import datetime
from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, UniqueConstraint, Text, Boolean, DateTime
from sqlalchemy.orm import mapped_column, Mapped, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel


class Badge(BaseModel):
    __tablename__ = "badges"

    code: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True, comment="배지 코드")
    badge_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True, comment="배지명")
    category: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True, comment="배지 분류")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="배지 설명")
    condition: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="배지 획득 조건(JSON)")
    maintain_condition: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="유지 조건(JSON)")
    system_benefits: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="시스템 혜택(JSON)")
    governance_benefits: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="거버넌스 혜택(JSON)")
    image: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="뱃지 아이콘 URL")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true", index=True)


class UserBadge(BaseModel):
    __tablename__ = "user_badges"

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    badge_id: Mapped[int] = mapped_column(Integer, ForeignKey("badges.id"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="EARNED",
        server_default="EARNED",
        index=True,
        comment="PENDING_ACCEPTANCE | EARNED | REVOKED",
    )
    source: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="AUTO | MANUAL")
    evidence: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="획득 근거(Receipts & Logs)")
    is_visible_on_profile: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true", comment="프로필 표시 여부")
    earned_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, comment="획득 시각")
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, comment="회수 시각")

    __table_args__ = (UniqueConstraint("user_id", "badge_id"),)
