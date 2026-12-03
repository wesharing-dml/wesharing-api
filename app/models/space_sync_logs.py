"""
API&D 연동 실패 로그.
우리 DB 트랜잭션은 성공했으나 API&D 호출이 실패한 경우 기록하여 재시도/분석용으로 사용.
"""
from typing import Optional, Dict, Any

from sqlalchemy import String, Integer, Text, Index
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel


class SpaceSyncLog(BaseModel):
    __tablename__ = "space_sync_logs"
    __table_args__ = (Index("idx_space_sync_logs_space_id", "space_id"), Index("idx_space_sync_logs_operation", "operation"))

    space_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True, comment="우리 공간 id")
    operation: Mapped[str] = mapped_column(String(20), nullable=False, index=True, comment="create | update | delete")
    request_payload: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True, comment="API&D로 보낸 요청 본문(일부)")
    response_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="HTTP 상태 코드")
    response_body: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="응답 본문(에러 시)")
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="예외/에러 메시지")
