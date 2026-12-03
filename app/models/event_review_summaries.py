from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class EventReviewSummaryCache(BaseModel):
    """APIND 리뷰 AI 요약 캐시."""

    __tablename__ = "event_review_summary_caches"
    __table_args__ = (
        UniqueConstraint("event_id", "review_type", "locale", name="uq_event_review_summary_cache_event_type_locale"),
        Index("idx_event_review_summary_caches_space_type", "space_id", "review_type"),
        Index("idx_event_review_summary_caches_space_type_locale", "space_id", "review_type", "locale"),
        Index("idx_event_review_summary_caches_last_review", "last_review_id"),
    )

    event_id: Mapped[int] = mapped_column(Integer, ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id", ondelete="CASCADE"), nullable=False, index=True)
    review_type: Mapped[str] = mapped_column(String(30), nullable=False, comment="SPACE_REVIEW | EVENT_REVIEW")
    locale: Mapped[str] = mapped_column(String(10), nullable=False, default="ko", server_default="ko", comment="AI 요약 언어 locale")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="SUCCESS", server_default="SUCCESS", comment="SUCCESS | ERROR")
    review_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0", comment="APIND 요약 반영 리뷰 수")
    ai_summary: Mapped[str | None] = mapped_column(Text, nullable=True, comment="APIND AI 리뷰 요약")
    last_review_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("event_reviews.id", ondelete="SET NULL"), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="APIND 리뷰 요약 마지막 동기화 시각")
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True, comment="APIND 요청 payload")
    response: Mapped[dict[str, Any] | str | None] = mapped_column(JSONB, nullable=True, comment="APIND 응답 body")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True, comment="APIND 동기화 실패 메시지")
