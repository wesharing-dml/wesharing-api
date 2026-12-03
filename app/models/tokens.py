from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, Enum as SQLEnum, Index, DECIMAL
from sqlalchemy.orm import mapped_column, Mapped
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel
from app.schemas.tokens import TokenType, TokenSource


class Token(BaseModel):
    """토큰 테이블 - Presence Token과 Care Token 통합"""

    __tablename__ = "tokens"
    __table_args__ = (
        # 복합 인덱스
        Index("idx_tokens_user_type", "user_id", "token_type"),
        Index("idx_tokens_user_created", "user_id", "created_at"),
        Index("idx_tokens_booking", "booking_id"),
    )

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="토큰 수령자 ID")
    token_type: Mapped[TokenType] = mapped_column(SQLEnum(TokenType, name="token_type"), nullable=False, comment="토큰 유형 (PRESENCE/CARE)")
    source: Mapped[TokenSource] = mapped_column(SQLEnum(TokenSource, name="token_source"), nullable=False, comment="토큰 발급 출처")
    amount: Mapped[float] = mapped_column(DECIMAL(10, 2), nullable=False, comment="토큰 양")

    # 관련 정보
    booking_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("bookings.id"), nullable=True, comment="관련 예약 ID (있는 경우)")
    space_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=True, comment="관련 공간 ID (있는 경우)")

    # Care Token의 경우 승인자 정보
    approver_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True, comment="승인자 ID (Care Token의 경우)")
    approver_role: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="승인자 역할 (SPACE_STEWARD/SPACE_OWNER/PLATFORM_ADMIN)")

    # 증빙 및 메타데이터
    evidence: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="증빙 자료 (사진 URL, 보고서 등)")
    token_metadata: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="기타 메타데이터 (체크인 시간, 참여 시간 등)")

    # 관계 설정은 relationships.py에서 수행
