"""User profile (1:1 with User). B3 기본정보 + B4 관심분야. draft → complete."""

from typing import Optional, Any
from sqlalchemy import ForeignKey, UniqueConstraint, String
from sqlalchemy.orm import mapped_column, Mapped, relationship
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import Text

from app.models import BaseModel


class UserProfile(BaseModel):
    __tablename__ = "user_profiles"
    __table_args__ = (UniqueConstraint("user_id", name="uq_user_profiles_user_id"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)

    # B3: 기본정보
    nickname: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    location: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    brief_introduction: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    profile_image: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="S3 URL")

    # B4: 관심 분야 (태그 배열)
    interest_spaces: Mapped[Optional[Any]] = mapped_column(JSONB, nullable=True, comment="관심공간 태그 목록")
    interest_activities: Mapped[Optional[Any]] = mapped_column(JSONB, nullable=True, comment="관심활동 태그 목록")
    role_participation_intention: Mapped[Optional[Any]] = mapped_column(JSONB, nullable=True, comment="역할 참여 의사 태그 목록")

    # draft: 임시저장 / complete: 재능까지 완료했거나 재능 없이 등록
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft", index=True)

    user: Mapped["User"] = relationship("User", back_populates="user_profile", lazy="select")
