from typing import Optional, Any
from sqlalchemy import String, ForeignKey, Text
from sqlalchemy.orm import mapped_column, Mapped, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel


class UserTalent(BaseModel):
    __tablename__ = "user_talents"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    talent_id: Mapped[int] = mapped_column(ForeignKey("talents.id"), nullable=False, index=True)
    proficiency_level: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # B5/B7: 재능 관련 5개 필드 배열 → JSON (실무기술/전문지식/희망분야/자격 등)
    talent_details: Mapped[Optional[Any]] = mapped_column(JSONB, nullable=True, comment="재능 관련 필드 배열 JSON")

    talent: Mapped["Talent"] = relationship("Talent", lazy="select", overlaps="talents")