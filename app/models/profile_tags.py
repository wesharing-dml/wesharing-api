"""B4 프로필 태그 상수 테이블. 관심공간/관심활동/역할 참여 의사. 추후 관리자 페이지에서 CRUD."""

from typing import Optional
from sqlalchemy import String, Integer, Boolean, Index
from sqlalchemy.orm import mapped_column, Mapped

from app.models import BaseModel

PROFILE_TAG_CATEGORY_INTEREST_SPACES = "interest_spaces"
PROFILE_TAG_CATEGORY_INTEREST_ACTIVITIES = "interest_activities"
PROFILE_TAG_CATEGORY_ROLE_PARTICIPATION = "role_participation_intention"

PROFILE_TAG_CATEGORIES = (
    PROFILE_TAG_CATEGORY_INTEREST_SPACES,
    PROFILE_TAG_CATEGORY_INTEREST_ACTIVITIES,
    PROFILE_TAG_CATEGORY_ROLE_PARTICIPATION,
)


class ProfileTag(BaseModel):
    __tablename__ = "profile_tags"
    __table_args__ = (Index("idx_profile_tags_category_active", "category", "is_active"),)

    category: Mapped[str] = mapped_column(String(50), nullable=False, index=True, comment="interest_spaces | interest_activities | role_participation_intention")
    label: Mapped[str] = mapped_column(String(100), nullable=False, comment="FE 표시 라벨")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="정렬 순서")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="노출 여부 (관리자에서 비활성화 가능)")
