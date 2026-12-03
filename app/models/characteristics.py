from sqlalchemy import Integer, String, Text, Boolean, ForeignKey, UniqueConstraint, Enum as SQLEnum, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import BaseModel

from app.utils.enum_util import CharacteristicCategory


class Characteristic(BaseModel):
    __tablename__ = "characteristics"
    __table_args__ = (
        UniqueConstraint("category", "content"),
        # 복합 인덱스 - 쿼리 최적화
        Index("idx_characteristics_category_content_active", "category", "content", "is_active"),
        Index("idx_characteristics_content_active", "content", "is_active"),
    )

    category: Mapped[CharacteristicCategory] = mapped_column(
        SQLEnum(CharacteristicCategory, name="characteristic_category"), nullable=False, index=True
    )  # 분류 카테고리
    content: Mapped[str] = mapped_column(String(100), nullable=False, index=True)  # 실제 특성 내용
    description: Mapped[str] = mapped_column(Text)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    # 관계 설정
    space_characteristics = relationship("SpaceCharacteristic", back_populates="characteristic")


class SpaceCharacteristic(BaseModel):
    __tablename__ = "space_characteristics"

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=False, index=True)
    characteristic_id: Mapped[int] = mapped_column(Integer, ForeignKey("characteristics.id"), nullable=False, index=True)

    # 관계 설정
    space = relationship("Space", back_populates="space_characteristics")
    characteristic = relationship("Characteristic", back_populates="space_characteristics")

    __table_args__ = (UniqueConstraint("space_id", "characteristic_id"),)
