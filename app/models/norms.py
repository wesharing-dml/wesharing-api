from sqlalchemy import Integer, Text, Boolean, ForeignKey, UniqueConstraint, Enum as SQLEnum, String, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import BaseModel

from app.utils.enum_util import NormCategory


class Norm(BaseModel):
    __tablename__ = "norms"
    __table_args__ = (
        UniqueConstraint("content", "category"),
        # 복합 인덱스 - 쿼리 최적화
        Index("idx_norms_category_content_active", "category", "content", "is_active"),
        Index("idx_norms_content_active", "content", "is_active"),
    )

    category: Mapped[NormCategory] = mapped_column(SQLEnum(NormCategory, name="norm_category"), nullable=False, index=True)
    content: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    space_norms = relationship("SpaceNorm", back_populates="norm")


class SpaceNorm(BaseModel):
    __tablename__ = "space_norms"

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=False, index=True)
    norm_id: Mapped[int] = mapped_column(Integer, ForeignKey("norms.id"), nullable=False, index=True)

    space = relationship("Space", back_populates="space_norms")
    norm = relationship("Norm", back_populates="space_norms")

    __table_args__ = (UniqueConstraint("space_id", "norm_id"),)
