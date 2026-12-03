from sqlalchemy import Integer, String, Text, Boolean, ForeignKey, UniqueConstraint, Enum as SQLEnum, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import BaseModel
from app.utils.enum_util import TemporalPatternCategory


class TemporalPattern(BaseModel):
    __tablename__ = "temporal_patterns"
    __table_args__ = (
        UniqueConstraint("content", "category"),
        # 복합 인덱스 - 쿼리 최적화
        Index("idx_temporal_patterns_category_content_active", "category", "content", "is_active"),
        Index("idx_temporal_patterns_content_active", "content", "is_active"),
    )

    category: Mapped[TemporalPatternCategory] = mapped_column(
        SQLEnum(TemporalPatternCategory, name="temporal_pattern_category"), nullable=False, index=True
    )
    content: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    space_temporal_patterns = relationship("SpaceTemporalPattern", back_populates="temporal_pattern")


class SpaceTemporalPattern(BaseModel):
    __tablename__ = "space_temporal_patterns"

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=False, index=True)
    temporal_pattern_id: Mapped[int] = mapped_column(Integer, ForeignKey("temporal_patterns.id"), nullable=False, index=True)

    space = relationship("Space", back_populates="space_temporal_patterns")
    temporal_pattern = relationship("TemporalPattern", back_populates="space_temporal_patterns")

    __table_args__ = (UniqueConstraint("space_id", "temporal_pattern_id"),)
