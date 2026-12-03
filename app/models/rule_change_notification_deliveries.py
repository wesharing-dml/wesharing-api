from sqlalchemy import ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class RuleChangeNotificationDelivery(BaseModel):
    """룰 변경 제안별 공간 제공자 알림의 1회 발송 보장 기록."""

    __tablename__ = "rule_change_notification_deliveries"
    __table_args__ = (
        UniqueConstraint("apind_proposal_id", "user_id", name="uq_rule_change_notification_delivery"),
        Index("idx_rule_change_notification_delivery_proposal", "apind_proposal_id"),
    )

    apind_proposal_id: Mapped[str] = mapped_column(String(255), nullable=False)
    dml_proposal_id: Mapped[str] = mapped_column(String(320), nullable=False)
    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    notification_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("push_notifications.id", ondelete="SET NULL"), nullable=True)
