from typing import Optional
from sqlalchemy import String, Integer, Text
from sqlalchemy.orm import mapped_column, Mapped
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel


class RuleTemplate(BaseModel):
    """규칙 템플릿 테이블 모델"""

    __tablename__ = "rule_templates"

    # 기본 정보
    template_name: Mapped[str] = mapped_column(String(200), nullable=False, comment="템플릿 이름")
    template_type: Mapped[str] = mapped_column(String(50), nullable=True, comment="템플릿 유형")
    category: Mapped[str] = mapped_column(String(100), nullable=True, comment="카테고리")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="설명")

    # 적용 조건
    applicable_conditions: Mapped[dict] = mapped_column(JSONB, nullable=False, comment="적용 가능 조건")

    # 학습 데이터
    deliberation_ids: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="학습 소스 숙의 ID들")
    space_id: Mapped[int] = mapped_column(Integer, nullable=True, comment="사용 장소 ID")

    # 메타데이터
    version: Mapped[str] = mapped_column(String(20), default="1.0", comment="버전")
    status: Mapped[str] = mapped_column(String(30), default="ACTIVE", comment="상태")
