from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import mapped_column, Mapped

from app.models import BaseModel


class ChatMessage(BaseModel):
    __tablename__ = "chat_messages"
    __table_args__ = (
        # 복합 인덱스 - 세션별 시간순 메시지 조회
        Index("idx_chat_messages_session_created_at", "session_id", "created_at"),
    )

    session_id: Mapped[Optional[str]] = mapped_column(String, nullable=True, index=True)
    message: Mapped[dict] = mapped_column(JSONB, nullable=False)  # Union[str, dict] stored as JSONB
    message_type: Mapped[Optional[str]] = mapped_column(String, nullable=True, index=True)


class Session(BaseModel):
    __tablename__ = "sessions"
    __table_args__ = (
        # 복합 인덱스 - 사용자별 최근 세션 조회
        Index("idx_sessions_user_id_created_at", "user_id", "created_at"),
        # GIN 인덱스 - JSONB 배열 검색
        Index("idx_sessions_user_ids", "user_ids", postgresql_using="gin"),
    )

    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    user_ids: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)  # Array of user IDs for multi-user sessions (JSONB for @> operator)
    session_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    did_session: Mapped[Optional[str]] = mapped_column(String, nullable=True, index=True)
    session_data: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
