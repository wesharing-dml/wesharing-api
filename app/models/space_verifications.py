from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import BaseModel


class SpaceVerificationRequest(BaseModel):
    __tablename__ = "space_verification_requests"
    __table_args__ = (
        Index("idx_space_verification_requests_space", "space_id"),
        Index("idx_space_verification_requests_requester", "requester_user_id"),
        Index("idx_space_verification_requests_status", "status"),
    )

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id", ondelete="CASCADE"), nullable=False)
    requester_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    verification_type: Mapped[str] = mapped_column(String(30), nullable=False, comment="OFFICIAL | RELATION_BASED")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="REQUESTED", server_default="REQUESTED", comment="REQUESTED | IN_REVIEW | APPROVED | REJECTED | CANCELLED | EXPIRED")
    attachment_files: Mapped[Optional[list[dict[str, Any]]]] = mapped_column(JSONB, nullable=True, comment="검증 요청 첨부 파일 목록")
    ocr_review_result: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="공식 검증 OCR 자동심사 결과")
    request_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="요청자 메모")
    submitted_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow, comment="요청 제출 시각")
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, comment="최종 결정 시각")

    space = relationship("Space")
    requester = relationship("User", foreign_keys=[requester_user_id])
    reviews = relationship("SpaceVerificationReview", back_populates="verification_request")


class SpaceVerificationReview(BaseModel):
    __tablename__ = "space_verification_reviews"
    __table_args__ = (
        UniqueConstraint("verification_request_id", "reviewer_user_id", name="uq_space_verification_review_request_reviewer"),
        Index("idx_space_verification_reviews_request", "verification_request_id"),
        Index("idx_space_verification_reviews_reviewer", "reviewer_user_id"),
        Index("idx_space_verification_reviews_decision", "decision"),
    )

    verification_request_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("space_verification_requests.id", ondelete="CASCADE"),
        nullable=False,
    )
    reviewer_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    decision: Mapped[str] = mapped_column(String(30), nullable=False, comment="APPROVE | REJECT | REQUEST_CHANGES")
    management_checks: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="위치/운영/사진 등 공간 관리 여부 확인 항목")
    review_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="검증 의견")
    endorsement_opt_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false", comment="보증 선택 여부")
    submitted_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow, comment="검토 제출 시각")

    verification_request = relationship("SpaceVerificationRequest", back_populates="reviews")
    reviewer = relationship("User", foreign_keys=[reviewer_user_id])
