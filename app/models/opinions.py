from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, Text, Boolean, DECIMAL, DateTime, func
from sqlalchemy.orm import relationship, mapped_column, Mapped
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel
from datetime import datetime


class Opinion(BaseModel):
    """의견 기록 테이블 모델"""

    __tablename__ = "opinions"

    deliberation_id: Mapped[int] = mapped_column(Integer, ForeignKey("deliberations.id"), nullable=False, comment="숙의 ID")
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, comment="참여자 ID")
    peer_group_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("peer_groups.id"), nullable=True, comment="피어 그룹 ID")

    # E → C → S 구조
    excitement: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="흥미로운 점")
    concerns: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="우려사항")
    suggestions: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="해결 제안")

    # 분석 결과
    excitement_themes: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="흥미 테마 분석")
    concern_categories: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="우려 카테고리 분석")
    suggestion_feasibility: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="제안 실현 가능성")
    sentiment_analysis: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="감정 분석")
    key_themes: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="핵심 테마")
    conflict_indicators: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="갈등 지표")
    solution_quality_score: Mapped[Optional[float]] = mapped_column(DECIMAL(3, 2), nullable=True, comment="해결책 품질 점수")

    # 메타데이터
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, comment="제출 시각")
    response_time_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="응답 소요 시간")
    interaction_method: Mapped[str] = mapped_column(String(50), default="CHAT", comment="상호작용 방법")
    is_final: Mapped[bool] = mapped_column(Boolean, default=True, comment="최종 의견 여부")
    revision_count: Mapped[int] = mapped_column(Integer, default=0, comment="수정 횟수")

    # 관계 설정
    # deliberation relationship은 relationships.py에서 설정
    # peer_group relationship은 relationships.py에서 설정
