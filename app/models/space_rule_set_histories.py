from typing import Optional, Dict, Any, TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel

if TYPE_CHECKING:
    from app.models.space_rule_sets import SpaceRuleSet
else:
    SpaceRuleSet = "SpaceRuleSet"


class SpaceRuleSetHistory(BaseModel):
    __tablename__ = "space_rule_set_histories"
    __table_args__ = (
        Index("idx_space_rule_set_histories_rule_set_id", "space_rule_set_id"),
        Index("idx_space_rule_set_histories_created_at", "created_at"),
        Index("idx_space_rule_set_histories_version", "space_rule_set_id", "major_version", "minor_version"),
        UniqueConstraint(
            "space_rule_set_id",
            "major_version",
            "minor_version",
            name="uq_space_rule_set_histories_version",
        ),
    )

    space_rule_set_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("space_rule_sets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="공간 규칙 ID",
    )
    before: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="변경 전 값(변경된 필드만)")
    after: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="변경 후 값(변경된 필드만)")
    major_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="주요 규칙 버전. INITIAL=1, 시스템/직접수정 시 증가")
    minor_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="경량 숙의 규칙 버전. 경량 숙의 승인 시 증가")
    parent_revision_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("space_rule_set_histories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="직전 버전 규칙 이력 ID",
    )
    change_type: Mapped[Optional[str]] = mapped_column(
        String(30),
        nullable=True,
        comment="INITIAL | LIGHT_DELIBERATION | SYSTEM_REVIEW | OWNER_EDIT. 기존 감사 이력은 null",
    )
    created_by_user_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="변경 또는 승인 주체 사용자 ID",
    )

    space_rule_set = relationship("SpaceRuleSet", back_populates="histories")
    parent_revision = relationship("SpaceRuleSetHistory", remote_side="SpaceRuleSetHistory.id", foreign_keys=[parent_revision_id])
