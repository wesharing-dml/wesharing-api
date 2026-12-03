from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.utils.enum_util import BaseEnum


class PushNotificationType(BaseEnum):
    SYSTEM_NOTICE = "SYSTEM_NOTICE"
    SPACE_UPDATED = "SPACE_UPDATED"
    SPACE_RULE_UPDATED = "SPACE_RULE_UPDATED"
    EVENT_STATUS_CHANGED = "EVENT_STATUS_CHANGED"
    DELIBERATION_REQUESTED = "DELIBERATION_REQUESTED"
    EVENT_REVIEW_REQUEST = "EVENT_REVIEW_REQUEST"
    BOOKING_STATUS_CHANGED = "BOOKING_STATUS_CHANGED"
    BADGE_EARNED = "BADGE_EARNED"
    EVENT_ISSUE_UPDATED = "EVENT_ISSUE_UPDATED"
    RULE_CHANGE_PROPOSAL_CREATED = "RULE_CHANGE_PROPOSAL_CREATED"
    PEER_GROUP_JOIN_REQUEST_UPDATED = "PEER_GROUP_JOIN_REQUEST_UPDATED"


class PushDeliveryStatus(BaseEnum):
    QUEUED = "QUEUED"
    SENT = "SENT"
    FAILED = "FAILED"


class PushPlatform(BaseEnum):
    IOS = "IOS"
    ANDROID = "ANDROID"
    WEB = "WEB"


class PushTokenRegisterRequest(BaseModel):
    fcm_token: str = Field(..., description="FCM registration token")
    platform: PushPlatform = Field(..., description="디바이스 플랫폼")
    device_id: Optional[str] = Field(None, description="앱에서 관리하는 디바이스 식별자")
    app_version: Optional[str] = Field(None, description="앱 버전")
    device_metadata: Optional[Dict[str, Any]] = Field(None, description="기타 디바이스 메타데이터")


class PushTokenResponse(BaseModel):
    id: int
    user_id: int
    platform: PushPlatform
    device_id: Optional[str] = None
    is_active: bool = True
    app_version: Optional[str] = None
    last_seen_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class PushNotificationResponse(BaseModel):
    id: int
    notification_type: PushNotificationType
    category: str = Field("normal", description="알림 카테고리. 기본값 normal")
    title: str
    body: str
    push_click_action: str = Field("OPEN_NOTIFICATIONS", description="OS 푸시 클릭 시 알림 목록으로 이동. 알림 카드 클릭은 기존 action_code를 사용합니다.")
    landing_screen: str = "notifications"
    landing_endpoint: str = "/api/notifications/me"
    landing_deep_link: Optional[str] = None
    title_i18n: Optional[Dict[str, str]] = Field(None, description="알림 제목 다국어 맵. 예: {ko, en}")
    body_i18n: Optional[Dict[str, str]] = Field(None, description="알림 본문 다국어 맵. 예: {ko, en}")
    action_code: Optional[str] = Field(
        None,
        description=(
            "알림 클릭 시 FE 라우팅용 액션 코드.\n"
            "예: PROPOSER_OPTION_SELECTION_REQUIRED, PEER_EVIDENCE_REVIEW_REQUEST, "
            "LIGHT_REVIEW_REQUIRED, LIGHT_REVIEW_APPROVED(경량숙의 승인 후 결제 페이지 이동), LIGHT_REVIEW_REWORK_REQUIRED, "
            "PEER_SUPPORT_REQUEST, PROPOSER_EVIDENCE_REVIEW_RESULT, "
            "CHECKOUT_EVIDENCE_REQUIRED, EVENT_REVIEW_REQUIRED, EVENT_COMPLETED, EVENT_HOST_SUMMARY_READY, "
            "EVENT_HOST_REVIEW_SUMMARY_READY, EVENT_CANCELLED, EVENT_SPACE_USAGE_REJECTED, EVENT_PARTICIPATION_CANCELLED, "
            "EVENT_AUTO_APPROVED, EVENT_PAYMENT_COMPLETED, SPACE_USAGE_COMPLETED_REVIEW_READY, "
            "SPACE_USAGE_COMPLETION_SUPPLEMENT_REQUIRED, SPACE_USAGE_COMPLETION_ADDITIONAL_REVIEW_REQUIRED, "
            "SPACE_USAGE_COMPLETION_SUPPLEMENT_SUBMITTED, "
            "PARTICIPANT_CHECKED_OUT, "
            "EVENT_CHECKIN_HOST(운영자 체크인/라이브 대시보드), EVENT_CHECKIN_REQUIRED(참여자 체크인/이용 현황), "
            "BADGE_EARNED, BADGE_ACCEPT_REQUIRED(deprecated), PROOF_SUBMISSION_REQUIRED, PROOF_SUPPLEMENT_REQUIRED, "
            "ISSUE_ACTION_REQUIRED, ISSUE_STATUS_UPDATED, ISSUE_RESOLVED, ISSUE_UNRESOLVABLE, "
            "RULE_VOTE_REQUIRED, PEER_INVITE_ACCEPT_REQUIRED, "
            "PEER_GROUP_MEMBER_INVITE_NUDGE, ROLE_SPACE_DISCOVERY_NUDGE, "
            "SPACE_VERIFICATION_REQUIRED, SPACE_VERIFICATION_APPROVED, SPACE_VERIFICATION_FAILED"
            ", TALENT_VERIFICATION_APPROVED, TALENT_VERIFICATION_FAILED"
        ),
    )
    target_endpoint: Optional[str] = Field(None, description="FE가 상세 데이터를 다시 불러올 API endpoint")
    target_method: str = Field("GET", description="target_endpoint 호출 방식")
    target_params: Optional[Dict[str, Any]] = Field(
        None,
        description="endpoint 호출 시 필요한 path/query 파라미터. 이벤트 종료/공간 사용 완료 알림(EVENT_REVIEW_REQUIRED/EVENT_COMPLETED/EVENT_HOST_REVIEW_SUMMARY_READY/SPACE_USAGE_COMPLETED_REVIEW_READY)은 event_id와 proposer_id를 포함합니다.",
    )
    payload: Optional[Dict[str, Any]] = Field(
        None,
        description="FE가 즉시 활용할 수 있는 추가 데이터. 이벤트 종료/공간 사용 완료 알림(EVENT_REVIEW_REQUIRED/EVENT_COMPLETED/EVENT_HOST_REVIEW_SUMMARY_READY/SPACE_USAGE_COMPLETED_REVIEW_READY)은 event_id, lifecycle_status, action_code, proposer_id를 포함합니다.",
    )
    delivery_status: PushDeliveryStatus = PushDeliveryStatus.QUEUED
    scheduled_at: Optional[datetime] = Field(None, description="예약 발송 시각. null이면 즉시 발송 대상")
    is_read: bool = False
    read_at: Optional[datetime] = None
    sent_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    action_completed: bool = Field(False, description="해당 알림의 CTA/처리 액션이 이미 완료되어 히스토리로만 표시해야 하는지 여부")
    completed_action_code: Optional[str] = Field(None, description="완료를 발생시킨 액션 코드. 예: LIGHT_REVIEW_APPROVED")
    action_completed_at: Optional[str] = Field(None, description="알림 액션 완료 시각 ISO 문자열")
    display_at: Optional[datetime] = Field(None, description="알림 카드 표시 기준 시각. 현재는 알림 생성 시각(created_at)과 동일합니다.")
    display_date: Optional[str] = Field(None, description="알림 카드 표시용 생성일. created_at 기준 YYYY-MM-DD 문자열입니다.")

    class Config:
        from_attributes = True


class PushNotificationListResponse(BaseModel):
    items: List[PushNotificationResponse] = Field(default_factory=list)
    total_count: int = 0
    limit: int = 20
    offset: int = 0


class PushNotificationReadResponse(BaseModel):
    success: bool = True
    item: PushNotificationResponse


class PushNotificationDeleteResponse(BaseModel):
    success: bool = True
    notification_id: int


class PushNotificationReadAllResponse(BaseModel):
    success: bool = True
    updated_count: int = 0


class PushNotificationCategoryCount(BaseModel):
    category: str
    unread_count: int = 0
    total_count: int = 0


class PushNotificationDestinationCount(BaseModel):
    destination: str = Field(..., description="profile | trust")
    unread_count: int = 0
    total_count: int = 0


class TrustOverviewResponse(BaseModel):
    unread_total_count: int = 0
    profile_unread_count: int = Field(0, description="Profile 알림 미읽음 수")
    trust_unread_count: int = Field(0, description="Trust 알림 미읽음 수")
    category_counts: List[PushNotificationCategoryCount] = Field(default_factory=list)
    destination_counts: List[PushNotificationDestinationCount] = Field(default_factory=list)
    recent_items: List[PushNotificationResponse] = Field(default_factory=list)
