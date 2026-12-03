"""
이벤트 리뷰(EventReview). 참여자가 이벤트 종료 후 작성.
Event : EventReview = 1 : N (이벤트당 참여자별 1건, event_id+user_id 유니크).
"""
from datetime import datetime
from typing import Optional, TYPE_CHECKING
from sqlalchemy import DateTime, String, Integer, ForeignKey, Text, Index, UniqueConstraint
from sqlalchemy.orm import mapped_column, Mapped, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel

if TYPE_CHECKING:
    from app.models.events import Event  # noqa: F401
    from app.models.users import User  # noqa: F401
else:
    import app.models.events  # noqa: F401
    import app.models.users  # noqa: F401


class EventReview(BaseModel):
    """이벤트 리뷰. 참여한 사용자만 작성 가능, 이벤트당 1인 1회."""

    __tablename__ = "event_reviews"
    __table_args__ = (
        UniqueConstraint("event_id", "user_id", name="uq_event_reviews_event_user"),
        Index("idx_event_reviews_event_id", "event_id"),
        Index("idx_event_reviews_user_id", "user_id"),
    )

    event_id: Mapped[int] = mapped_column(Integer, ForeignKey("events.id"), nullable=False, index=True, comment="이벤트 ID")
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="리뷰 작성자(참여자) user id")

    # 전반 경험 (1~5)
    overall_experience_rating: Mapped[int] = mapped_column(Integer, nullable=False, comment="전반적 이벤트 경험 별점 1~5")
    # 공간 적합도: good_fit | average | disappointing
    space_suitability: Mapped[str] = mapped_column(String(30), nullable=False, comment="공간 적합도: good_fit / average / disappointing")
    # 공간 분위기 키워드 (복수 선택)
    atmosphere_keywords: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="공간 분위기 키워드 목록 e.g. [\"편안함\", \"집중\"]")
    one_line_comment: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="한 줄 코멘트 (선택)")

    # 세부 평가 (1~5, 선택)
    space_rating: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="장소 만족도 1~5")
    content_rating: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="컨텐츠 만족도 1~5")
    operation_rating: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="운영 만족도 1~5")
    food_rating: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="음식 만족도 1~5")

    additional_comments: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="추가 의견")
    # 운영 조정 피드백: none | needed | strongly_needed
    operation_adjustment_feedback: Mapped[Optional[str]] = mapped_column(String(30), nullable=True, comment="공간 사용 시 조정 필요 여부: none / needed / strongly_needed")
    final_open_comments: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="다음 이용자/호스트에게 남기는 팁·소감")
    review_images: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="리뷰 첨부 이미지 목록")
    space_condition_review: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True,
        comment="이벤트 제안자 리뷰 첨부 사진에 대한 APIND 공간 상태 AI 검토 결과",
    )

    # APIND가 리뷰 원문에서 추출한 규칙 변경 맥락. 리뷰 수정 시 최신 분석 결과로 교체한다.
    apind_rule_change_contexts: Mapped[Optional[list]] = mapped_column(
        JSONB,
        nullable=True,
        comment="APIND 리뷰 분석 규칙 변경 맥락 목록(context_tag, direction, evidence, confidence, analysis_version)",
    )
    apind_rule_change_analysis_status: Mapped[Optional[str]] = mapped_column(
        String(30),
        nullable=True,
        comment="PENDING | SUCCESS | ERROR",
    )
    apind_rule_change_analyzed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime,
        nullable=True,
        comment="APIND 규칙 변경 맥락 분석 시각",
    )

    event = relationship("Event", back_populates="reviews", foreign_keys=[event_id])
    user = relationship("User", back_populates="event_reviews", foreign_keys=[user_id])
