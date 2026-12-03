"""Provider submissions and immutable payment/payout evidence shared with admin."""

from datetime import datetime
from decimal import Decimal
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, CheckConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from app.models import BaseModel


class ProviderCompliance(BaseModel):
    __tablename__ = "provider_compliance"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True, nullable=False)
    legacy_paid_provider: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    grace_started_at: Mapped[datetime | None] = mapped_column(DateTime)
    reminder_dismissed_at: Mapped[datetime | None] = mapped_column(DateTime)


class ProviderBusinessSubmission(BaseModel):
    __tablename__ = "provider_business_submissions"
    __table_args__ = (CheckConstraint("status IN ('PENDING','VERIFIED','NEEDS_CHANGES','WITHDRAWN')", name="ck_provider_business_status"),)
    request_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    registration_number: Mapped[str] = mapped_column(String(10), nullable=False)
    company_name: Mapped[str] = mapped_column(String(200), nullable=False)
    representative_name: Mapped[str] = mapped_column(String(100), nullable=False)
    document_key: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="PENDING", server_default="PENDING")
    public_reason: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    reviewed_by_admin_id: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class ProviderAccountSubmission(BaseModel):
    __tablename__ = "provider_account_submissions"
    request_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    bank_name: Mapped[str] = mapped_column(String(100), nullable=False)
    account_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    account_last4: Mapped[str] = mapped_column(String(4), nullable=False)
    account_holder: Mapped[str] = mapped_column(String(100), nullable=False)
    document_key: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="PENDING", server_default="PENDING")
    public_reason: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    reviewed_by_admin_id: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class ProviderPaymentSnapshot(BaseModel):
    __tablename__ = "provider_payment_snapshots"
    __table_args__ = (CheckConstraint("captured_amount >= 0 AND usage_amount >= 0"),)
    payment_id: Mapped[int] = mapped_column(ForeignKey("event_payments.id"), unique=True, nullable=False)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), nullable=False)
    space_id: Mapped[int] = mapped_column(ForeignKey("spaces.id"), nullable=False)
    provider_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    space_name: Mapped[str] = mapped_column(String(500), nullable=False)
    currency: Mapped[str] = mapped_column(String(10), default="KRW", server_default="KRW")
    is_free: Mapped[bool] = mapped_column(Boolean, nullable=False)
    usage_end_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    captured_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    usage_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    fee_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    platform_fee_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    community_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    risk_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    risk_recipient: Mapped[str] = mapped_column(String(20), default="PROVIDER", server_default="PROVIDER")
    historical_basis_unverified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    pricing_basis: Mapped[dict] = mapped_column(JSONB, nullable=False)


class ProviderRefundRecord(BaseModel):
    __tablename__ = "provider_refund_records"
    __table_args__ = (UniqueConstraint("payment_id", "external_reference"), CheckConstraint("amount >= 0"))
    payment_id: Mapped[int] = mapped_column(ForeignKey("event_payments.id"), nullable=False, index=True)
    external_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    usage_refund_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    risk_refund_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    allocated_by_admin_id: Mapped[int | None] = mapped_column(Integer)


class ProviderMonthlySettlement(BaseModel):
    __tablename__ = "provider_monthly_settlements"
    __table_args__ = (UniqueConstraint("provider_user_id", "target_month"),)
    provider_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    target_month: Mapped[str] = mapped_column(String(7), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="SCHEDULED", server_default="SCHEDULED")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    calculation: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    calculation_fingerprint: Mapped[str | None] = mapped_column(String(64))
    confirmed_fingerprint: Mapped[str | None] = mapped_column(String(64))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    confirmed_by_admin_id: Mapped[int | None] = mapped_column(Integer)
    hold_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, server_default="0")
    hold_reason: Mapped[str | None] = mapped_column(Text)
    adjustment_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, server_default="0")
    adjustment_reason: Mapped[str | None] = mapped_column(Text)
    adjustment_event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id"))
    adjustment_inquiry_id: Mapped[int | None] = mapped_column(Integer)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime)
    due_at: Mapped[datetime | None] = mapped_column(DateTime)
    zero_completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    zero_reason: Mapped[str | None] = mapped_column(Text)


class ProviderPayoutRecord(BaseModel):
    __tablename__ = "provider_payout_records"
    __table_args__ = (UniqueConstraint("request_id"), CheckConstraint("amount > 0"))
    settlement_id: Mapped[int] = mapped_column(ForeignKey("provider_monthly_settlements.id"), nullable=False, index=True)
    account_submission_id: Mapped[int] = mapped_column(ForeignKey("provider_account_submissions.id"), nullable=False)
    request_id: Mapped[str] = mapped_column(String(36), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    paid_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    recorded_by_admin_id: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence_key: Mapped[str] = mapped_column(Text, nullable=False)
    account_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)


class ProviderAuditLog(BaseModel):
    __tablename__ = "provider_audit_logs"
    provider_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    actor_admin_id: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    record_type: Mapped[str] = mapped_column(String(50), nullable=False)
    record_id: Mapped[int] = mapped_column(Integer, nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")


PROVIDER_TABLES = [
    ProviderCompliance,
    ProviderBusinessSubmission,
    ProviderAccountSubmission,
    ProviderPaymentSnapshot,
    ProviderRefundRecord,
    ProviderMonthlySettlement,
    ProviderPayoutRecord,
    ProviderAuditLog,
]
