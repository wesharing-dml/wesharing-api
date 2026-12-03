from typing import Optional, Dict, Any

from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class Term(BaseModel):
    """서비스 전반에서 재사용하는 약관/안내/체크리스트 항목."""

    __tablename__ = "terms"
    __table_args__ = (
        UniqueConstraint("term_key", "locale", name="uq_terms_term_key_locale"),
        Index("idx_terms_type_category_active", "term_type", "category", "is_active"),
        Index("idx_terms_type_category_locale_active", "term_type", "category", "locale", "is_active"),
        Index("idx_terms_sort_order", "sort_order"),
    )

    current_revision_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("term_revisions.id", ondelete="RESTRICT"), nullable=True)

    term_key: Mapped[str] = mapped_column(String(100), nullable=False, comment="고정 term key")
    locale: Mapped[str] = mapped_column(String(10), nullable=False, default="ko", server_default="ko", comment="표시 언어 locale")
    term_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="약관 묶음 종류 e.g. EVENT_PAYMENT",
    )
    category: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="세부 카테고리 e.g. PRICING_INFO | OPERATION_CHECKLIST | EVENT_COVENANT",
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False, comment="항목 제목")
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="화면에 보여줄 본문")
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="필수 동의/필수 체크 여부")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="사용 여부")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="정렬 순서")
    metadata_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="표시용 메타데이터")
