from datetime import datetime
from typing import Optional, Dict, Any, TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel

if TYPE_CHECKING:
    from app.models.users import User
else:
    User = "User"


class UserPushToken(BaseModel):
    __tablename__ = "user_push_tokens"
    __table_args__ = (
        Index("idx_user_push_tokens_user_active", "user_id", "is_active"),
        Index("idx_user_push_tokens_device_id", "device_id"),
    )

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    fcm_token: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True, comment="FCM registration token")
    platform: Mapped[str] = mapped_column(String(20), nullable=False, comment="IOS / ANDROID / WEB")
    device_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="앱 내부 디바이스 식별자")
    app_version: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    device_metadata: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)

    user = relationship("User", back_populates="push_tokens")
