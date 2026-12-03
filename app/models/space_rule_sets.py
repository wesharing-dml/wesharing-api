"""
공간 규칙 세트.

- 1 Space : 1 SpaceRuleSet
- status: draft / completed
- registration_stage: FE가 마지막으로 저장한 규칙 등록 화면
- outcome / governance / admin_rules: 규칙 화면의 주요 입력 데이터
"""
from typing import Optional, Dict, Any, TYPE_CHECKING

from sqlalchemy import Integer, Text, String, Boolean, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel

if TYPE_CHECKING:
    from app.models.spaces import Space
    from app.models.space_rule_set_histories import SpaceRuleSetHistory
else:
    Space = "Space"
    SpaceRuleSetHistory = "SpaceRuleSetHistory"


class SpaceRuleSet(BaseModel):
    __tablename__ = "space_rule_sets"
    __table_args__ = (
        Index("idx_space_rule_sets_space_id", "space_id"),
        Index("idx_space_rule_sets_space_active", "space_id", "is_active"),
    )

    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id", ondelete="CASCADE"), nullable=False, index=True)
    # 규칙 상태: draft / completed
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft", server_default="draft")
    # FE 진행 상태: 규칙 등록에서 마지막으로 저장한 화면
    registration_stage: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True, comment="space_category | operation_policy | capacity_setting | group_setting | time_setting | management_setting | pricing_setting | outcome_setting | final_review"
    )
    # 아웃컴/운영 의도
    outcome_description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 거버넌스 방식 — 허가/숙의/피어
    governance_method: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True
    )  # PERMISSION | DELIBERATION | PEER
    governance_details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 화면별 구조화 규칙 묶음 (인원/식음료·비용/소음/정리·장비/시간 등) → JSONB
    admin_rules: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    # 활성 여부: 공간당 현재 적용 규칙 1건만 True
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    # 다단계 자동저장으로 시작된 공간 제공자 수정의 최초 활성 규칙 스냅샷.
    # final_review에서 단일 OWNER_EDIT 버전을 만들기 위한 내부 상태다.
    owner_edit_base_snapshot: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)

    space = relationship("Space", back_populates="space_rule_sets")
    histories = relationship("SpaceRuleSetHistory", back_populates="space_rule_set")
