from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class UserTermConsent(BaseModel):
    """회원이 특정 약관 버전에 동의하거나 철회한 변경 불가 이력."""

    __tablename__ = "user_term_consents"
    __table_args__ = (
        ForeignKeyConstraint(["term_id", "term_revision_id"], ["term_revisions.term_id", "term_revisions.id"], ondelete="RESTRICT"),
        Index("idx_user_term_consents_user_active", "user_id", "withdrawn_at"),
        Index("idx_user_term_consents_term", "term_id"),
    )

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    term_id: Mapped[int] = mapped_column(Integer, ForeignKey("terms.id", ondelete="RESTRICT"), nullable=False)
    term_revision_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    term_key: Mapped[str] = mapped_column(String(100), nullable=False, comment="동의 시점 약관 키")
    document_type: Mapped[str] = mapped_column(String(50), nullable=False, comment="SERVICE_TERMS | PRIVACY_POLICY | LOCATION_TERMS")
    document_version: Mapped[str] = mapped_column(String(30), nullable=False, comment="동의 시점 문서 버전")
    consent_source: Mapped[str] = mapped_column(String(50), nullable=False, default="settings", server_default="settings")
    consented_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
