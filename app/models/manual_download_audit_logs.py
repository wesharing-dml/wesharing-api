from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class ManualDownloadAuditLog(Base):
    """사용자 매뉴얼 다운로드 감사 기록. 수정/삭제하지 않는 append-only 로그다."""

    __tablename__ = "manual_download_audit_logs"
    __table_args__ = (
        Index("idx_manual_download_audit_logs_manual_created", "manual_id", "created_at"),
        Index("idx_manual_download_audit_logs_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="다운로드를 요청한 사용자 ID",
    )
    manual_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="Admin 매뉴얼 문서 ID")
    outcome: Mapped[str] = mapped_column(String(30), nullable=False, comment="SUCCESS/NOT_FOUND/STORAGE_UNAVAILABLE")
    error_code: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="실패 시 고정 오류 코드")
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        server_default=func.now(),
        comment="다운로드 처리 시각(UTC)",
    )
