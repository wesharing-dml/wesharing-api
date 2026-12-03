from sqlalchemy import Integer, String, Text, Boolean, ForeignKey, UniqueConstraint, Enum as SQLEnum, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import BaseModel
from app.utils.enum_util import OutcomeAffordanceCategory


class OutcomeAffordance(BaseModel):
    __tablename__ = "outcome_affordances"
    __table_args__ = (
        UniqueConstraint("content", "category"),
        # 복합 인덱스 - 쿼리 최적화
        Index("idx_outcome_affordances_category_content_active", "category", "content", "is_active"),
        Index("idx_outcome_affordances_content_active", "content", "is_active"),
    )

    category: Mapped[OutcomeAffordanceCategory] = mapped_column(
        SQLEnum(OutcomeAffordanceCategory, name="outcome_affordance_category"), nullable=False, index=True
    )
    content: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    space_outcome_affordances = relationship("SpaceOutcomeAffordance", back_populates="outcome_affordance")


class SpaceOutcomeAffordance(BaseModel):
    __tablename__ = "space_outcome_affordances"

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=False, index=True)
    outcome_affordance_id: Mapped[int] = mapped_column(Integer, ForeignKey("outcome_affordances.id"), nullable=False, index=True)

    space = relationship("Space", back_populates="space_outcome_affordances")
    outcome_affordance = relationship("OutcomeAffordance", back_populates="space_outcome_affordances")

    __table_args__ = (UniqueConstraint("space_id", "outcome_affordance_id"),)
