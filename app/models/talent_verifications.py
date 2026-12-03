from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import BaseModel


class TalentVerificationRequest(BaseModel):
    __tablename__ = "talent_verification_requests"
    __table_args__ = (
        Index("idx_talent_verification_requests_requester", "requester_user_id"),
        Index("idx_talent_verification_requests_user_talent", "user_talent_id"),
        Index("idx_talent_verification_requests_talent", "talent_id"),
        Index("idx_talent_verification_requests_status", "status"),
        Index("idx_talent_verification_requests_share_token", "share_token"),
    )

    requester_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    user_talent_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("user_talents.id", ondelete="SET NULL"), nullable=True)
    talent_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("talents.id", ondelete="SET NULL"), nullable=True)
    talent_category: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, comment="재능 카테고리")
    talent_name: Mapped[str] = mapped_column(String(200), nullable=False, comment="재능명 또는 직접 입력값")
    verification_type: Mapped[str] = mapped_column(String(30), nullable=False, comment="OFFICIAL | RELATION_BASED")
    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="REQUESTED",
        server_default="REQUESTED",
        comment="REQUESTED | IN_REVIEW | APPROVED | REJECTED | CANCELLED | EXPIRED",
    )
    attachment_files: Mapped[Optional[list[dict[str, Any]]]] = mapped_column(JSONB, nullable=True, comment="재능 검증 첨부 파일 목록")
    ocr_review_result: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="공식 재능 검증 OCR 자동심사 결과")
    ocr_processing_state: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="비민감 OCR 시도/오류/알림 이력")
    ocr_next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    portfolio_urls: Mapped[Optional[list[str]]] = mapped_column(JSONB, nullable=True, comment="포트폴리오 URL 목록")
    request_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="요청자 메모")
    share_token: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, unique=True, comment="관계 기반 검증 공유 토큰")
    submitted_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow, comment="요청 제출 시각")
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, comment="최종 결정 시각")

    requester = relationship("User", foreign_keys=[requester_user_id])
    user_talent = relationship("UserTalent", foreign_keys=[user_talent_id])
    talent = relationship("Talent", foreign_keys=[talent_id])
    reviews = relationship("TalentVerificationReview", back_populates="verification_request")


class TalentVerificationReview(BaseModel):
    __tablename__ = "talent_verification_reviews"
    __table_args__ = (
        UniqueConstraint("verification_request_id", "reviewer_user_id", name="uq_talent_verification_review_request_reviewer"),
        Index("idx_talent_verification_reviews_request", "verification_request_id"),
        Index("idx_talent_verification_reviews_reviewer", "reviewer_user_id"),
        Index("idx_talent_verification_reviews_decision", "decision"),
    )

    verification_request_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("talent_verification_requests.id", ondelete="CASCADE"),
        nullable=False,
    )
    reviewer_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    decision: Mapped[str] = mapped_column(String(30), nullable=False, comment="APPROVE | REJECT | REQUEST_CHANGES")
    review_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="검증 의견")
    endorsement_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="보증 메시지")
    submitted_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow, comment="검토 제출 시각")

    verification_request = relationship("TalentVerificationRequest", back_populates="reviews")
    reviewer = relationship("User", foreign_keys=[reviewer_user_id])
