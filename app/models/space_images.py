from sqlalchemy import String, Integer, ForeignKey, Index
from sqlalchemy.orm import mapped_column, Mapped, relationship

from app.models import BaseModel


class SpaceImage(BaseModel):
    """공간 이미지/비디오 등 자산 테이블"""

    __tablename__ = "space_images"
    __table_args__ = (
        Index("idx_space_images_space_id", "space_id"),
        Index("idx_space_images_space_id_sort", "space_id", "sort"),
    )

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=False, comment="공간 ID")
    type: Mapped[str] = mapped_column(String(50), nullable=False, comment="자산 타입 (image, video, etc.)")
    key: Mapped[str] = mapped_column(String, nullable=False, comment="S3 키 또는 파일 경로")
    sort: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="정렬 순서")

    # Relationship
    space = relationship("Space", back_populates="space_images")
