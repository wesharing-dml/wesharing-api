from datetime import datetime
from typing import Optional, Dict, Any, TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel

if TYPE_CHECKING:
    from app.models.users import User
else:
    User = "User"


class PushNotification(BaseModel):
    __tablename__ = "push_notifications"
    __table_args__ = (
        Index("idx_push_notifications_user_created", "user_id", "created_at"),
        Index("idx_push_notifications_user_read", "user_id", "is_read"),
        Index("idx_push_notifications_delivery_status", "delivery_status"),
    )

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    notification_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True, comment="알림 종류")
    category: Mapped[str] = mapped_column(String(50), nullable=False, default="normal", server_default="normal", index=True, comment="알림 카테고리")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    target_endpoint: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, comment="FE가 다시 호출할 API endpoint")
    target_method: Mapped[str] = mapped_column(String(10), nullable=False, default="GET", server_default="GET")
    target_params: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    payload: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)
    delivery_status: Mapped[str] = mapped_column(String(20), nullable=False, default="QUEUED", server_default="QUEUED", index=True)
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True, comment="예약 발송 시각. null이면 즉시 발송 대상")
    send_attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    user = relationship("User", back_populates="push_notifications")

    @property
    def action_code(self) -> str | None:
        """
        FE 라우팅을 위한 명시적 액션 코드.
        - 우선순위: payload.action_code
        - 하위호환: 기존 알림은 target_endpoint/category/payload 힌트로 추론
        """
        payload = self.payload if isinstance(self.payload, dict) else {}
        raw = payload.get("action_code")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()

        target = (self.target_endpoint or "").strip().lower()
        source = str(payload.get("source") or "").strip().lower()
        kind = str(payload.get("kind") or "").strip().lower()

        if self.notification_type == "BADGE_EARNED" or "/badges/me" in target:
            return "BADGE_EARNED"
        if "light-review" in target:
            event_status = str(payload.get("event_status") or "").strip().lower()
            if event_status == "risk_completed":
                return "LIGHT_REVIEW_APPROVED"
            if event_status == "light_deliberation_required" and self.category == "issue_rule_adjustment":
                return "LIGHT_REVIEW_REWORK_REQUIRED"
            return "LIGHT_REVIEW_REQUIRED"
        if "light-review" in target or kind == "light_review_request":
            return "LIGHT_REVIEW_REQUIRED"
        if "join-requests" in target:
            request_type = str(payload.get("request_type") or "").strip().lower()
            status = str(payload.get("status") or "").strip().upper()
            if target.endswith("/me") or request_type == "invitation":
                return "PEER_INVITE_ACCEPT_REQUIRED"
            if status == "PENDING":
                return "PEER_GROUP_APPLICATION_AVAILABLE"
        if "/proposer-review" in target or source == "peer_aggregate_ready":
            return "PROPOSER_OPTION_SELECTION_REQUIRED"
        if "/runtime/checkout" in target:
            return "CHECKOUT_EVIDENCE_REQUIRED"
        if "/runtime/issues" in target:
            status = str(payload.get("status") or "").strip().upper()
            title = str(self.title or "").strip()
            if title in {"조치가 완료되었습니다", "Action completed"} or status == "RESOLVED":
                return "ISSUE_RESOLVED"
            if title in {"조치가 완료되지 않았습니다", "Action could not be completed"} or status == "UNRESOLVABLE":
                return "ISSUE_UNRESOLVABLE"
            if title in {"실시간 피드백 상태가 업데이트되었습니다", "Feedback status updated"} or status == "IN_PROGRESS":
                return "ISSUE_STATUS_UPDATED"
            if title in {"새로운 피드백이 접수되었습니다", "New feedback received"}:
                return "FEEDBACK_RECEIVED"
            return "ISSUE_ACTION_REQUIRED"
        if "rule-vote" in target or "rule_vote" in kind:
            return "RULE_VOTE_REQUIRED"
        if "rule-change/proposals" in target or kind == "rule_change_proposal":
            return "RULE_CHANGE_PROPOSAL_CREATED"
        if "supplement" in kind or "supplement" in source:
            return "PROOF_SUPPLEMENT_REQUIRED"
        if kind == "evidence_review":
            return "PEER_EVIDENCE_REVIEW_REQUEST"
        if "evidence-request" in target:
            return "PROPOSER_EVIDENCE_REVIEW_RESULT"
        if self.category == "proof_submission":
            return "PROOF_SUBMISSION_REQUIRED"
        if self.category == "peer_verification_request":
            return "PEER_SUPPORT_REQUEST"
        if self.category == "badge_management":
            return "BADGE_EARNED"
        if self.category == "payment_booking":
            return "PAYMENT_EXPIRING_SOON"
        if self.category == "trust_asset_update":
            return "TRUST_RECORD_UPDATED"
        return None
