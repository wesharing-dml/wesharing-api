from __future__ import annotations

from typing import Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import BaseModel


class CSInquiry(BaseModel):
    __tablename__ = "cs_inquiries"
    __table_args__ = (
        Index("idx_cs_inquiries_writer_created", "writer_user_id", "created_at"),
        Index("idx_cs_inquiries_type_status", "inquiry_type", "inquiry_status"),
    )

    inquiry_type: Mapped[str] = mapped_column(String(30), nullable=False, comment="문의 카테고리")
    title: Mapped[str] = mapped_column(String(200), nullable=False, comment="문의 제목")
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="문의 내용")
    writer_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="문의 작성자",
    )
    inquiry_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="RECEIVED",
        server_default="RECEIVED",
        comment="문의 상태",
    )
    cs_reply: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="CS 답변")
    replied_at: Mapped[Optional[DateTime]] = mapped_column(DateTime, nullable=True, comment="답변 시각")
    replied_by_user_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="답변자 사용자 ID",
    )

    writer = relationship("User", foreign_keys=[writer_user_id])
    replied_by = relationship("User", foreign_keys=[replied_by_user_id])
