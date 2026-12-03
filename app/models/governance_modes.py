from sqlalchemy import Integer, Text, Boolean, ForeignKey, UniqueConstraint, Enum as SQLEnum, String, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import BaseModel


from app.utils.enum_util import GovernanceModeCategory


class GovernanceMode(BaseModel):
    __tablename__ = "governance_modes"
    __table_args__ = (
        UniqueConstraint("content", "category"),
        # 복합 인덱스 - 쿼리 최적화
        Index("idx_governance_modes_category_content_active", "category", "content", "is_active"),
        Index("idx_governance_modes_content_active", "content", "is_active"),
    )

    category: Mapped[GovernanceModeCategory] = mapped_column(
        SQLEnum(GovernanceModeCategory, name="governance_mode_category"), nullable=False, index=True
    )
    content: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    space_governance_modes = relationship("SpaceGovernanceMode", back_populates="governance_mode")


class SpaceGovernanceMode(BaseModel):
    __tablename__ = "space_governance_modes"

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=False, index=True)
    governance_mode_id: Mapped[int] = mapped_column(Integer, ForeignKey("governance_modes.id"), nullable=False, index=True)

    space = relationship("Space", back_populates="space_governance_modes")
    governance_mode = relationship("GovernanceMode", back_populates="space_governance_modes")

    __table_args__ = (UniqueConstraint("space_id", "governance_mode_id"),)
