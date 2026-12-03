from app.services.space_provider_availability_service import provider_available, assert_new_reservation_allowed
from app.services.moderation_visibility_service import suppress_personal_summary
from app.services.moderation_core import policy_lock, assert_transaction_allowed, assert_no_sanction, assert_relation_allowed, assert_counterparties_allowed, audit
from app.services.policy_access_service import enforce_confirmed_trade_access
from app.services.consent_policy_service import booking_contact_snapshot, consent_status, reservation_contact_for_owner
"""
이벤트 제안/수정/참여/리뷰 API.
"""
import logging
import json
import secrets
import traceback
import math
import re
from copy import deepcopy
from collections import Counter
from datetime import date, datetime, time, timedelta
from typing import Any, List, Literal
from urllib.parse import parse_qs, unquote, urlsplit

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Header, HTTPException, Query, Request, UploadFile, File, Form
from pydantic import ValidationError
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.config.base_config import config
from app.config.brand import brand
from app.routes.qr_entry import qr_entry_link
from app.config.db import get_async_db
from app.i18n.messages import normalize_locale
from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_deliberations import EventDeliberation
from app.models.event_live_issues import EventLiveIssue
from app.models.event_participants import EventParticipant
from app.models.event_payments import EventPayment
from app.models.event_review_summaries import EventReviewSummaryCache
from app.models.event_runtime_qr_codes import EventRuntimeQrCode
from app.models.event_reviews import EventReview
from app.models.events import Event
from app.models.norms import SpaceNorm
from app.models.outcome_affordances import SpaceOutcomeAffordance
from app.models.spaces import Space
from app.models.terms import Term
from app.models.users import User
from app.routes.users import get_user_from_token
from app.services.space_calendar_service import (
    conflict_occupancy_details,
    event_booking_windows,
    event_schedule_availability_code,
    find_calendar_conflict,
    release_event_occupancy,
    release_remaining_event_occupancy,
    space_zone,
)
from app.services.did_business_service import revoke_usage_proofs_for_event, verify_usage_proof_for_event_user
from app.schemas.event_reviews import EventReviewCreateRequest, EventReviewResponse, EventReviewStatusResponse, EventReviewUpdateRequest
from app.schemas.events import (
    EarlyEventEndResponse,
    EventIssueCreateRequest,
    EventIssueCreateResponse,
    EventIssueDetailResponse,
    EventIssueEvaluationRequest,
    EventIssueEvaluationResponse,
    EventIssueFormMetaResponse,
    EventIssueProcessRequest,
    EventIssueProcessResponse,
    EventLiveIssueItemResponse,
    EventLiveIssueListResponse,
    EventIssueProgressStep,
    EventFalloutGuideResponse,
    EventFalloutNextAction,
    EventProposerSummary,
    EventRuntimeHostDashboardResponse,
    EventRuntimeCheckoutResponse,
    EventRuntimeCheckoutConditionReview,
    EventRuntimeCheckoutImageAsset,
    EventRuntimeCheckoutSubmitRequest,
    EventRuntimeRecentActivityItem,
    EventRecommendedSpaceItem,
    EventRecommendedSpaceListResponse,
    EventSettlementDetailResponse,
    EventSettlementBreakdown,
    EventSettlementEventSummary,
    EventSettlementUserSummary,
    EventReviewSummaryEventInfo,
    EventReviewSummaryResponse,
    EventReviewSummaryReviewItem,
    EventReviewUserExperienceSummary,
    EventParticipationApplyRequest,
    EventParticipationCancelRequest,
    EventParticipationCancelResponse,
    EventParticipantApplicantResponse,
    EventParticipantListResponse,
    EventParticipationRuleItem,
    EventParticipationViewResponse,
    EventCancelRequest,
    EventCancelResponse,
    EventConfirmedCondition,
    EventSearchItem,
    EventSearchListResponse,
    EventProposalCheckResponse,
    EventRiskAnalysisResultPatchRequest,
    EventRiskAnalysisResultResponse,
    EventProposalPatchRequest,
    EventProposalRequest,
    SpaceOnlyReservationRequest,
    EventProposalResponse,
    EventQrCheckInRequest,
    EventQrCheckInResponse,
    EventQrCheckInPreviewResponse,
    EventQrCheckInStatusRequest,
    EventQrCheckInStatusResponse,
    EventRuntimeQrResponse,
    EventRuntimeStatusResponse,
    EventRuntimeStatusRuleSummary,
    EventCompletionReviewCheckoutResponse,
    EventCompletionReviewDecisionOption,
    EventCompletionReviewEventInfo,
    EventCompletionReviewRecord,
    EventCompletionReviewRelatedReviewStatus,
    EventCompletionReviewResponse,
    EventCompletionReviewSubmitRequest,
    normalize_event_issue_category,
)
from app.schemas.notifications import PushNotificationType
from app.services import api_and_d_client, kakao_map_client, risk_score_calculator
from app.services.badge_policy_service import evaluate_award_and_notify_badges
from app.services.deliberation_notification_service import enqueue_peer_evidence_review_requests_if_ready
from app.services.deep_link_service import build_universal_link, event_link_pair
from app.services.event_lifecycle_service import (
    complete_event_early,
    EVENT_LIFECYCLE_APPROVED,
    EVENT_LIFECYCLE_CANCELLED,
    EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS,
    EVENT_LIFECYCLE_EVENT_COMPLETED,
    EVENT_LIFECYCLE_EVENT_IN_PROGRESS,
    EVENT_LIFECYCLE_EXPIRED_UNPAID,
    EVENT_LIFECYCLE_FAILED,
    EVENT_LIFECYCLE_GENERAL_DELIBERATION_REQUIRED,
    EVENT_LIFECYCLE_LIGHT_DELIBERATION_REQUIRED,
    EVENT_LIFECYCLE_PAYMENT_COMPLETED,
    EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS,
    EVENT_LIFECYCLE_PAYMENT_PENDING,
    EVENT_LIFECYCLE_POLICY_UNDER_REVIEW,
    EVENT_LIFECYCLE_PROPOSED,
    EVENT_LIFECYCLE_REJECTED,
    set_event_lifecycle_from_policy_status,
)
from app.services.event_policy_check_service import evaluate_event_policy_checks, with_policy_check_display_details
from app.services.event_payment_service import estimate_event_duration_hours
from app.services.event_entry_notice_service import (
    cancel_scheduled_event_entry_notices,
    enqueue_event_entry_notice_if_needed,
    entry_method_label as normalize_entry_method_label,
)
from app.services.event_operational_notification_service import (
    enqueue_participant_checked_out_notification,
    enqueue_space_usage_completion_review_result_notification,
    enqueue_space_usage_completion_supplement_submitted_notification,
    enqueue_space_usage_completed_review_notifications,
)
from app.services.push_notification_service import enqueue_push_notification
from app.services.rule_change_apind_service import submit_rule_change_signal_for_event
from app.services import operating_history_service as operating_history
from app.services.review_summary_apind_service import REVIEW_TYPE_EVENT, REVIEW_TYPE_SPACE, submit_review_to_apind_and_cache
from app.services.space_condition_review_service import (
    analyze_space_condition_images,
    normalize_persisted_space_condition_review,
)
from app.utils.file_util import S3FileUtil
from app.utils.display_labels import EQUIPMENT_LABELS, display_label_list
from app.utils.timezone_utils import (
    KST,
    UTC,
    event_window_from_legacy_kst,
    local_date_time_to_utc_naive,
    parse_date,
    parse_hhmm,
    parse_iso_datetime_to_utc_naive,
    utc_naive_to_kst,
    utc_naive_to_kst_date,
    utc_now_naive,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/events")

QR_CHECKIN_APP_PATH = "entry/check-in"

ALLOWED_CHECKOUT_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/heic", "image/heif"}
MAX_CHECKOUT_IMAGE_SIZE = 15 * 1024 * 1024
MIN_PROPOSER_CONDITION_REVIEW_IMAGE_COUNT = 2
MAX_CHECKOUT_IMAGE_COUNT = 10
SPACE_CONDITION_REVIEW_URL_TTL_SECONDS = 15 * 60
MAX_REVIEW_IMAGE_COUNT = 5
EVENT_PARTICIPATION_TERM_TYPE = "EVENT_PARTICIPATION"
EVENT_JOIN_BLOCKED_LIFECYCLE_STATUSES = {
    EVENT_LIFECYCLE_EVENT_COMPLETED,
    EVENT_LIFECYCLE_CANCELLED,
    EVENT_LIFECYCLE_REJECTED,
    EVENT_LIFECYCLE_FAILED,
    EVENT_LIFECYCLE_EXPIRED_UNPAID,
}
EVENT_SPACE_TIME_BLOCKING_LIFECYCLE_STATUSES = {
    EVENT_LIFECYCLE_PROPOSED,
    EVENT_LIFECYCLE_POLICY_UNDER_REVIEW,
    EVENT_LIFECYCLE_LIGHT_DELIBERATION_REQUIRED,
    EVENT_LIFECYCLE_GENERAL_DELIBERATION_REQUIRED,
    EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS,
    EVENT_LIFECYCLE_APPROVED,
    EVENT_LIFECYCLE_PAYMENT_PENDING,
    EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS,
    EVENT_LIFECYCLE_PAYMENT_COMPLETED,
    EVENT_LIFECYCLE_EVENT_IN_PROGRESS,
}
EVENT_PAYMENT_STEP_LIFECYCLE_STATUSES = {
    EVENT_LIFECYCLE_PAYMENT_PENDING,
    EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS,
}
EVENT_POLICY_APPROVED_LIFECYCLE_STATUSES = {
    EVENT_LIFECYCLE_APPROVED,
    EVENT_LIFECYCLE_PAYMENT_PENDING,
    EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS,
    EVENT_LIFECYCLE_PAYMENT_COMPLETED,
    EVENT_LIFECYCLE_EVENT_IN_PROGRESS,
    EVENT_LIFECYCLE_EVENT_COMPLETED,
}
EVENT_LIGHT_REVIEW_OPEN_LIFECYCLE_STATUSES = {
    EVENT_LIFECYCLE_PROPOSED,
    EVENT_LIFECYCLE_POLICY_UNDER_REVIEW,
    EVENT_LIFECYCLE_LIGHT_DELIBERATION_REQUIRED,
    EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS,
}
REVIEW_EDIT_WINDOW_DAYS = 14


def _extract_http_exception_code_content(exc: HTTPException) -> tuple[str | None, str | None]:
    detail = exc.detail
    if isinstance(detail, dict):
        code = detail.get("code")
        content = detail.get("content") or detail.get("message")
        return str(code) if code is not None else None, str(content) if content is not None else None
    if detail is None:
        return None, None
    return None, str(detail)


def _now_utc_naive() -> datetime:
    """서버 내부 기준 현재 시각(UTC naive)을 반환한다."""
    return utc_now_naive()


def _log_event_flow_http_exception(*, action: str, event_id: int, user_id: int, exc: HTTPException) -> None:
    code, content = _extract_http_exception_code_content(exc)
    logger.warning(
        "[EVENT_FLOW_ERROR] action=%s event_id=%s user_id=%s status=%s code=%s content=%s",
        action,
        event_id,
        user_id,
        exc.status_code,
        code,
        content,
    )


def _extract_space_lat_lng(space: Space) -> tuple[float, float] | None:
    coordinate = getattr(space, "coordinate", None)
    if not isinstance(coordinate, dict):
        return None
    lat = coordinate.get("lat", coordinate.get("latitude"))
    lng = coordinate.get("lng", coordinate.get("longitude"))
    try:
        if lat is None or lng is None:
            return None
        return float(lat), float(lng)
    except (TypeError, ValueError):
        return None


def _space_coordinate_payload(space: Space | None) -> dict[str, float] | None:
    if space is None:
        return None
    coord = _extract_space_lat_lng(space)
    if coord is None:
        return None
    return {"lat": coord[0], "lng": coord[1]}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(d_lon / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return r * c


def _normalize_recommendation_district(value: str | None) -> str | None:
    """주소 또는 행정구역 문자열에서 추천 필터용 시·군·구를 추출한다."""
    raw = re.sub(r"\s+", " ", (value or "").strip())
    if not raw:
        return None

    korean_units = re.findall(r"[가-힣]+?(?:특별자치시|특별시|광역시|특별자치도|시|군|구|도)", raw)
    for unit in reversed(korean_units):
        if unit.endswith(("구", "군")):
            return unit
        if unit.endswith("시") and not unit.endswith(("특별시", "광역시", "특별자치시")):
            return unit

    # 세종처럼 시·군·구 하위 단위가 없거나 해외 검색 위치도 명시적으로 지원한다.
    if korean_units:
        return korean_units[-1]
    return raw


def _space_matches_recommendation_district(space: Space, district: str) -> bool:
    address = re.sub(r"\s+", " ", (getattr(space, "address", None) or "").strip())
    if not address:
        return False
    return district.casefold() in address.casefold()


def _response_locale(locale: str | None = None, accept_language: str | None = None) -> str:
    return normalize_locale(locale or accept_language)


def _pick_locale_text(locale: str | None, ko: str, en: str) -> str:
    return en if normalize_locale(locale) == "en" else ko


def _translate_exact(value: Any, locale: str | None, mapping: dict[str, str]) -> Any:
    if normalize_locale(locale) != "en" or not isinstance(value, str):
        return value
    return mapping.get(value, value)


PROPOSAL_CHECK_EN_TEXT: dict[str, str] = {
    "공간 사용에 대한 공동 책임": "Shared responsibility for space use",
    "공간 운영 구조 / S4 운영 이력": "Space operation structure / S4 operation history",
    "운영 책임 구조와 분담 방식이 확인됩니다.": "The operating responsibility structure and role sharing are confirmed.",
    "운영 책임자·분담 방식 확인이 필요합니다.": "The operating owner and role-sharing method need confirmation.",
    "활동 형태 (이벤트)": "Activity type (event)",
    "이벤트 활동 강도 / E1": "Event activity intensity / E1",
    "고강도 활동 유형으로 추가 숙의가 필요할 수 있습니다.": "This is a high-intensity activity type and may require additional deliberation.",
    "활동 형태가 기준 범위 내입니다.": "The activity type is within the standard range.",
    "활동 형태 분류가 모호해 확인이 필요합니다.": "The activity type is ambiguous and needs confirmation.",
    "활동 주제 민감도 (이벤트)": "Topic sensitivity (event)",
    "공간 규칙 충돌 여부 / E5": "Potential conflict with space rules / E5",
    "민감 주제 포함으로 규칙 충돌 검토가 필요합니다.": "The activity includes a sensitive topic and needs a rule-conflict review.",
    "민감 주제 충돌이 확인되지 않습니다.": "No sensitive-topic conflict was found.",
    "최대 인원 수 (이벤트)": "Maximum participant count (event)",
    "수용 능력 비교 / S3 + E2": "Capacity comparison / S3 + E2",
    "예상 인원이 공간 최대 수용 인원을 초과해 인원 조정이 필요합니다.": "The expected participant count exceeds the space capacity and needs adjustment.",
    "수용 인원 임계치에 근접했습니다.": "The participant count is close to the capacity threshold.",
    "예상 인원이 수용 범위 내입니다.": "The expected participant count is within capacity.",
    "최소 인원 수 (이벤트)": "Minimum participant count (event)",
    "최소 이용 인원 비교 / S3 + E2": "Minimum participant comparison / S3 + E2",
    "예상 인원이 공간 최소 이용 인원보다 적어 인원 조정이 필요합니다.": "The expected participant count is below the space minimum and needs adjustment.",
    "소음·환경 영향 (이벤트 + 공간)": "Noise and environmental impact (event + space)",
    "공간 위치 영향 / S1 + E5": "Space location impact / S1 + E5",
    "주거/정숙 환경과 소음 영향이 충돌할 가능성이 높습니다.": "Noise impact is likely to conflict with a residential or quiet environment.",
    "소음 영향이 커 추가 숙의 검토가 필요합니다.": "The noise impact may be high and needs additional deliberation.",
    "소음 영향이 기준 범위 내입니다.": "Noise impact is within the standard range.",
    "장비·설비 사용 (이벤트)": "Equipment and facility use (event)",
    "장비 규모 / S2 + E2": "Equipment scale / S2 + E2",
    "공간에서 사용 제한한 장비가 이벤트 사용 장비에 포함되어 함께 조정이 필요합니다.": "The event includes equipment restricted by the space and needs adjustment.",
    "장비 규모 대비 공간 구조/안전 수준 확인이 필요합니다.": "The space structure and safety level need review for the equipment scale.",
    "대형 장비 사용으로 추가 숙의 검토가 필요합니다.": "Use of large equipment requires additional deliberation.",
    "장비 사용이 기준 범위 내입니다.": "Equipment use is within the standard range.",
    "식음료·위생 (공간 + 이벤트)": "Food, drinks, and hygiene (space + event)",
    "공간 규칙 충돌 / S2 + E5": "Conflict with space rules / S2 + E5",
    "이벤트 음주 계획이 공간 음주 정책과 충돌합니다.": "The event's alcohol plan conflicts with the space alcohol policy.",
    "이벤트 음식/식사 계획이 공간 음식 정책과 충돌합니다.": "The event's food or meal plan conflicts with the space food policy.",
    "식음료·위생 이슈 가능성으로 추가 숙의 검토가 필요합니다.": "Potential food, drink, or hygiene issues require additional deliberation.",
    "식음료·위생 조건이 기준 범위 내입니다.": "Food, drink, and hygiene conditions are within the standard range.",
    "참여자 구성 (이벤트)": "Participant composition (event)",
    "커뮤니티 영향 / E4": "Community impact / E4",
    "외부 공개형 참여로 추가 숙의 검토가 필요합니다.": "Open participation by external visitors requires additional deliberation.",
    "초대 기반 참여로 관리 가능한 범위입니다.": "Invitation-based participation is within a manageable range.",
    "내부 커뮤니티 중심 참여로 확인됩니다.": "Participation is centered on the internal community.",
    "운영 시간 (공간 + 이벤트)": "Operating hours (space + event)",
    "이벤트 날짜가 공휴일 휴무일이어서 공간 제공자의 명시적 예외 승인을 위한 함께 조정이 필요합니다.": "The requested day is a closed public holiday and requires the space provider's explicit exception approval through peer adjustment.",
    "공간 제공자가 현재 모임의 일정 예외를 명시적으로 승인했습니다.": "The space provider explicitly approved a schedule exception for this event.",
    "시간 리스크 / E3": "Time risk / E3",
    "이벤트 날짜가 공간 운영 기간을 벗어나 간단 조정이 필요합니다.": "The event date is outside the space operating period and needs light adjustment.",
    "이벤트 시간이 공간 운영 시간을 벗어나 간단 조정이 필요합니다.": "The event time is outside the space operating hours and needs light adjustment.",
    "야간 사용에 대한 확인이 필요합니다.": "Night-time use needs confirmation.",
    "운영 시간 조건이 기준 범위 내입니다.": "Operating-time conditions are within the standard range.",
    "공간 목적 확인": "Space purpose check",
    "Outcome Layer": "Outcome layer",
    "공간 활동 목표와 모임 설명의 표현이 달라 문구 비교만으로 정합성을 확정할 수 없습니다. 활동 목적의 관련성을 확인해 주세요.": "The space goals and event description use different wording, so text matching cannot establish their alignment. Please confirm how the activity relates to the space goals.",
    "활동 목표와 공간 아웃컴 정합성이 낮아 추가 숙의 검토가 필요합니다.": "The activity goals have low alignment with the space outcome and need additional deliberation.",
    "활동 목표와 공간 아웃컴이 정합합니다.": "The activity goals align with the space outcome.",
    "기타 항목": "Other items",
    "제안자 기타 특별 요청": "Proposer's additional special requests",
    "특별 요청 영향도가 높아 추가 숙의 검토가 필요합니다.": "The special request has high impact and needs additional deliberation.",
    "특별 요청에 대한 운영 확인이 필요합니다.": "The special request needs operational confirmation.",
    "추가 확인이 필요한 특별 요청이 없습니다.": "There are no special requests that require additional confirmation.",
    "운영 승인 방법 (공간)": "Approval method (space)",
    "공간 운영 승인 정책 / S5": "Space approval policy / S5",
    "공간 운영 승인 방법이 조건부 확인 필요로 설정되어 간단 조정이 필요합니다.": (
        "The space approval method is set to conditional review, so light adjustment is required."
    ),
    "공간 운영 승인 방법이 조정 필요로 설정되어 함께 조정이 필요합니다.": (
        "The space approval method is set to adjustment required, so peer adjustment is required."
    ),
    "바로 진행 가능한 공간 운영 승인 방법입니다.": "This space approval method can proceed immediately.",
    "문제 없음": "No issues",
    "간단 조정 필요": "Light adjustment required",
    "함께 조정 필요": "Peer adjustment required",
}


EVENT_RUNTIME_EN_TEXT: dict[str, str] = {
    "간단한 다과 허용": "Light snacks allowed",
    "반입 금지": "No outside food",
    "음식 반입 금지": "No outside food",
    "음주 금지": "No alcohol",
    "무선 마이크": "Wireless microphone",
    "빔 프로젝터": "Beam projector",
    "쓰레기 분리수거 및 배출": "Separate and dispose of trash",
    "가구 및 비품 원위치": "Return furniture and fixtures to their original positions",
    "사용 후 쓰레기 분리수거 및 원상복구가 필요합니다.": "Separate trash and restore the space after use.",
    "체크인 완료 후 셀프 체크아웃을 제출할 수 있습니다.": "You can submit self checkout after check-in is completed.",
    "이미 셀프 체크아웃이 완료되었습니다.": "Self checkout has already been completed.",
    "이벤트 흐름 중 오류가 발생해 복구 경로 안내가 필요합니다.": "An error occurred in the event flow. Recovery guidance is required.",
    "결제 재시도": "Retry payment",
    "결제 단계에서 실패한 경우 결제를 다시 시도합니다.": "If the payment step failed, try the payment again.",
    "이벤트 취소": "Cancel event",
    "진행이 어려운 경우 이벤트를 취소 처리합니다.": "Cancel the event if it cannot continue.",
    "운영 종료 시각까지 결제가 완료되지 않아 이벤트가 만료되었습니다.": "The event expired because payment was not completed by the operation end time.",
    "새 이벤트 제안": "Create a new event",
    "이용 시간이 경과한 이벤트는 새롭게 제안해야 합니다.": "An event whose usage time has passed must be proposed again.",
    "결제 승인에 실패했습니다.": "Payment approval failed.",
    "결제 승인 재시도": "Retry payment approval",
    "PG 결제 키를 다시 받아 결제 승인 API를 재호출합니다.": "Get a new PG payment key and call the payment approval API again.",
    "결제 취소": "Cancel payment",
    "결제를 취소하고 이벤트 상태를 정리합니다.": "Cancel the payment and clean up the event status.",
    "현재 이벤트는 취소 상태입니다.": "This event is currently cancelled.",
    "동일 공간으로 새 이벤트를 다시 제안할 수 있습니다.": "You can propose a new event for the same space.",
    "숙의 마감 시간이 경과했습니다.": "The deliberation deadline has passed.",
    "조정안 제출": "Submit adjustment",
    "마감 경과 시 조정안을 제출해 숙의를 재개합니다.": "Submit an adjustment to reopen deliberation after the deadline.",
    "피어그룹 재요청": "Request peer group again",
    "일반 숙의인 경우 피어그룹을 다시 선택해 요청합니다.": "For general deliberation, select and request a peer group again.",
    "현재 단계 계속 진행": "Continue current step",
    "현재 상태는 정상 플로우입니다.": "The current state is in the normal flow.",
    "공간 이용 수칙 및 안전 수칙을 확인했습니다.": "I have reviewed the space use and safety rules.",
    "이벤트 운영 규칙 및 정리 규칙을 확인했습니다.": "I have reviewed the event operation and cleanup rules.",
    "이벤트 참여 규칙 및 취소 정책에 동의합니다.": "I agree to the event participation rules and cancellation policy.",
    "이용시간": "Usage time",
    "장소": "Location",
    "출입방법": "Entry method",
    "소음 기준": "Noise standard",
    "정리 기준": "Cleanup standard",
    "이벤트명": "Event name",
    "참여 인원": "Participants",
    "활동 유형": "Activity type",
    "사용 장비": "Equipment",
    "식음료/음주": "Food, drinks, and alcohol",
    "음식": "Food",
    "음주": "Alcohol",
    "미등록": "Not provided",
    "특별 요청": "Special requests",
    "확정 규칙": "Confirmed rules",
    "을 확인하고 준수합니다.": " has been reviewed and will be followed.",
}


def _event_display_text(value: Any, locale: str | None = None) -> Any:
    return _translate_exact(value, locale, EVENT_RUNTIME_EN_TEXT)


def _event_display_text_list(value: Any, locale: str | None = None) -> list[str]:
    return [str(_event_display_text(item, locale)) for item in _to_text_list(value)]


def _event_display_joined(value: Any, locale: str | None = None) -> str | None:
    items = _event_display_text_list(value, locale)
    return ", ".join(items) if items else None


def _localize_event_runtime_text(value: str | None, locale: str | None = None) -> str | None:
    if value is None or normalize_locale(locale) != "en":
        return value
    translated = value
    for ko, en in sorted(EVENT_RUNTIME_EN_TEXT.items(), key=lambda item: len(item[0]), reverse=True):
        translated = translated.replace(ko, en)
    return translated


def _localize_proposal_check_result(result: dict[str, Any], locale: str | None, event_status: str | None = None) -> dict[str, Any]:
    response_locale = normalize_locale(locale)
    payload = with_policy_check_display_details(result, response_locale, adjustment_required=event_status in {"light_deliberation_required", "need_deliberation", "deliberation_requested"})
    if response_locale == "en":
        for collection_key in ("items", "mismatch_items"):
            collection = payload.get(collection_key)
            if not isinstance(collection, list):
                continue
            for item in collection:
                if not isinstance(item, dict):
                    continue
                for key in ("title", "risk", "reason"):
                    item[key] = _translate_exact(item.get(key), response_locale, PROPOSAL_CHECK_EN_TEXT)
                if isinstance(item.get("violation_summary"), dict):
                    item["violation_summary"]["reason"] = item.get("reason")
        review_result = payload.get("review_result")
        if isinstance(review_result, dict):
            review_result["message"] = _translate_exact(review_result.get("message"), response_locale, PROPOSAL_CHECK_EN_TEXT)
    return payload


def _event_next_step_hint(
    event: Event,
    *,
    is_completed: bool | None = None,
    payment_id: int | None = None,
) -> tuple[str, str | None, str | None]:
    lifecycle_status = _event_response_lifecycle_status(event) or ""
    if is_completed is None:
        is_completed = lifecycle_status == EVENT_LIFECYCLE_EVENT_COMPLETED
    next_step = "NONE"
    next_step_endpoint: str | None = None
    next_step_method: str | None = None
    if is_completed:
        next_step = "POST_EVENT"
    elif lifecycle_status in EVENT_PAYMENT_STEP_LIFECYCLE_STATUSES:
        next_step = "PAYMENT"
        next_step_endpoint = f"/api/payments/events/{event.id}"
        next_step_method = "GET" if payment_id is not None or lifecycle_status == EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS else "POST"
    elif lifecycle_status in {
        EVENT_LIFECYCLE_PAYMENT_COMPLETED,
        EVENT_LIFECYCLE_EVENT_IN_PROGRESS,
    }:
        next_step = "NONE"
    elif event.status == "risk_completed":
        if lifecycle_status not in {EVENT_LIFECYCLE_PAYMENT_COMPLETED, EVENT_LIFECYCLE_EVENT_IN_PROGRESS}:
            next_step = "PAYMENT"
            next_step_endpoint = f"/api/payments/events/{event.id}"
            next_step_method = "GET" if payment_id is not None or lifecycle_status == EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS else "POST"
    elif event.status == "light_deliberation_required":
        if lifecycle_status == EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS:
            next_step = "DELIBERATION_IN_PROGRESS"
        else:
            next_step = "LIGHT_REVIEW"
        next_step_endpoint = f"/api/deliberations/events/{event.id}/light-review/proposal-view"
        next_step_method = "GET"
    elif event.status == "need_deliberation":
        next_step = "GENERAL_DELIBERATION"
        next_step_endpoint = "/api/deliberations"
        next_step_method = "POST"
    elif event.status == "deliberation_requested":
        next_step = "DELIBERATION_IN_PROGRESS"
        next_step_endpoint = f"/api/deliberations/events/{event.id}"
        next_step_method = "GET"
    return next_step, next_step_endpoint, next_step_method


def _event_response_lifecycle_status(event: Event) -> str:
    if getattr(event, "early_ended_at", None) is not None:
        return EVENT_LIFECYCLE_EVENT_COMPLETED
    lifecycle_status = event.lifecycle_status or EVENT_LIFECYCLE_PROPOSED
    deliberation = event.__dict__.get("deliberation")
    if (
        event.status == "light_deliberation_required"
        and lifecycle_status in EVENT_LIGHT_REVIEW_OPEN_LIFECYCLE_STATUSES
        and deliberation is not None
        and getattr(deliberation, "status", None) == "IN_REVIEW"
    ):
        return EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS
    try:
        time_state = _event_time_state(event, now_dt=_now_utc_naive())
        if lifecycle_status == EVENT_LIFECYCLE_EVENT_COMPLETED and time_state == "in_use":
            return EVENT_LIFECYCLE_EVENT_IN_PROGRESS
        if lifecycle_status in {
            EVENT_LIFECYCLE_PAYMENT_COMPLETED,
            EVENT_LIFECYCLE_EVENT_IN_PROGRESS,
        } and time_state in {"today_after_end", "ended"}:
            return EVENT_LIFECYCLE_EVENT_COMPLETED
    except Exception:
        logger.exception("Failed to resolve response lifecycle status: event_id=%s", getattr(event, "id", None))
    return lifecycle_status


def _event_response_effective_status(event: Event) -> str:
    lifecycle_status = _event_response_lifecycle_status(event)
    if lifecycle_status in EVENT_POLICY_APPROVED_LIFECYCLE_STATUSES:
        return "risk_completed"
    if event.status == "light_deliberation_required" and lifecycle_status == EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS:
        return "deliberation_requested"
    return _event_response_policy_status(event)


def _event_response_policy_status(event: Event) -> str:
    raw_status = str(event.status or "").strip()
    allowed_statuses = {
        "risk_pending",
        "risk_completed",
        "light_deliberation_required",
        "need_deliberation",
        "deliberation_requested",
        "rejected",
        "cancelled",
    }
    if raw_status in allowed_statuses:
        return raw_status

    normalized_status = raw_status.lower()
    legacy_statuses = {
        "event_completed": "risk_completed",
        "completed": "risk_completed",
        "complete": "risk_completed",
        "approved": "risk_completed",
        "event_cancelled": "cancelled",
        "canceled": "cancelled",
    }
    if normalized_status in legacy_statuses:
        return legacy_statuses[normalized_status]
    return "risk_pending"


def _event_confirmed_conditions(event: Event) -> list[EventConfirmedCondition]:
    """Return A-option restrictions saved with the event's deliberation record.

    The conditions live in the deliberation audit trail rather than in a free-form
    event field, so the detail screen can distinguish a normal event value from a
    restriction accepted during together adjustment.
    """
    deliberation = event.__dict__.get("deliberation")
    context = getattr(deliberation, "approval_context", None) if deliberation is not None else None
    selected = context.get("selected_option") if isinstance(context, dict) else None
    applied = selected.get("applied_event_adjustments") if isinstance(selected, dict) else None
    rows = applied.get("confirmed_conditions") if isinstance(applied, dict) else None
    if not isinstance(rows, list):
        return []

    conditions: list[EventConfirmedCondition] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        field_key = str(row.get("field_key") or "").strip()
        label = str(row.get("label") or "").strip()
        adjusted_value = str(row.get("adjusted_value") or "").strip()
        if not (field_key and label and adjusted_value):
            continue
        original_value = row.get("original_value")
        conditions.append(
            EventConfirmedCondition(
                field_key=field_key,
                label=label,
                original_value=str(original_value) if original_value is not None else None,
                adjusted_value=adjusted_value,
                applied_to_event=bool(row.get("applied_to_event", False)),
            )
        )
    return conditions


def _event_to_response(
    event: Event,
    viewer_user_id: int | None = None,
    *,
    is_viewer_operator: bool = False,
    is_viewer_participant: bool = False,
    review_submitted: bool = False,
    checkout_status: str | None = None,
    my_application_status: str | None = None,
    reservation_contact: dict | None = None,
) -> EventProposalResponse:
    payment_id: int | None = None
    if viewer_user_id is not None:
        for payment in (event.payments or []):
            if payment.deleted_at is not None:
                continue
            if payment.user_id == viewer_user_id:
                payment_id = payment.id
                break
    lifecycle_status = _event_response_lifecycle_status(event)
    is_completed = lifecycle_status == "EVENT_COMPLETED"
    is_viewer_proposer = viewer_user_id is not None and int(event.proposer_id) == int(viewer_user_id)
    evidence_submitted = checkout_status == "CHECKED_OUT"
    evidence_submission_required = is_completed and checkout_status == "CHECKED_IN"
    review_required = (
        is_completed
        and (is_viewer_proposer or (
            is_viewer_participant and (getattr(event, "early_ended_at", None) is None or checkout_status == "CHECKED_OUT")
        ))
        and not review_submitted
        and not evidence_submission_required
    )

    next_step, next_step_endpoint, next_step_method = _event_next_step_hint(
        event,
        is_completed=is_completed,
        payment_id=payment_id,
    )
    if lifecycle_status == EVENT_LIFECYCLE_EVENT_IN_PROGRESS:
        if is_viewer_operator:
            next_step = "EVENT_RUNTIME_HOST"
            next_step_endpoint = f"/api/events/{event.id}/runtime/host-dashboard"
            next_step_method = "GET"
        elif is_viewer_participant:
            next_step = "EVENT_RUNTIME_PARTICIPANT"
            next_step_endpoint = f"/api/events/{event.id}/runtime/status"
            next_step_method = "GET"

    post_event_action = "NONE"
    post_event_action_label: str | None = None
    post_event_action_endpoint: str | None = None
    post_event_action_method: str | None = None
    if evidence_submission_required:
        post_event_action = "SUBMIT_EVIDENCE"
        post_event_action_label = "증빙 제출하기"
        post_event_action_endpoint = (
            f"/api/events/{event.id}/runtime/checkout/host"
            if is_viewer_operator
            else f"/api/events/{event.id}/runtime/checkout"
        )
        post_event_action_method = "POST"
    elif review_required:
        post_event_action = "WRITE_REVIEW"
        post_event_action_label = "리뷰 작성하기"
        post_event_action_endpoint = f"/api/events/{event.id}/review"
        post_event_action_method = "POST"
    elif is_completed and payment_id is not None:
        post_event_action = "VIEW_RECEIPT"
        post_event_action_label = "영수증 보기"
        post_event_action_endpoint = "/api/trust/receipts"
        post_event_action_method = "GET"
    if next_step == "POST_EVENT" and post_event_action_endpoint is not None:
        next_step_endpoint = post_event_action_endpoint
        next_step_method = post_event_action_method

    return EventProposalResponse(
        id=event.id,
        payment_id=payment_id,
        my_application_status=my_application_status,
        reservation_contact=reservation_contact,
        early_ended_at=getattr(event, "early_ended_at", None),
        space_id=event.space_id,
        proposer_id=event.proposer_id,
        activity_date=event.activity_date,
        activity_end_date=event.activity_end_date,
        time_slots=event.time_slots,
        start_time=event.start_time,
        end_time=event.end_time,
        activity_start_at=event.activity_start_at,
        activity_end_at=event.activity_end_at,
        title=event.title,
        expected_participants=event.expected_participants,
        purpose=event.purpose,
        categories=event.categories,
        participation_mode=event.participation_mode,
        equipment_types=event.equipment_types,
        noise_level=event.noise_level,
        food_policy=event.food_policy,
        alcohol_policy=event.alcohol_policy,
        confirmed_conditions=_event_confirmed_conditions(event),
        special_requests=event.special_requests,
        reservation_type=getattr(event, "reservation_type", "MEETING"),
        status=_event_response_policy_status(event),  # type: ignore[arg-type]
        lifecycle_status=lifecycle_status,  # type: ignore[arg-type]
        risk_assess_result=event.risk_assess_result,
        proposal_check_status=event.proposal_check_status,
        mismatch_count=event.mismatch_count,
        proposal_check_result=_localize_proposal_check_result(event.proposal_check_result, "ko", event.status) if isinstance(event.proposal_check_result, dict) else None,
        effective_event_status=_event_response_effective_status(event),  # type: ignore[arg-type]
        next_step=next_step,  # type: ignore[arg-type]
        next_step_endpoint=next_step_endpoint,
        next_step_method=next_step_method,  # type: ignore[arg-type]
        post_event_action=post_event_action,
        post_event_action_label=post_event_action_label,
        post_event_action_endpoint=post_event_action_endpoint,
        post_event_action_method=post_event_action_method,
        review_required=review_required,
        review_submitted=review_submitted,
        evidence_submission_required=evidence_submission_required,
        evidence_submitted=evidence_submitted,
        **event_link_pair(event.id),
        created_at=event.created_at.isoformat() if event.created_at else None,
    )


async def _build_event_response_context(
    session: AsyncSession,
    *,
    events: list[Event],
    user_id: int,
    operator_event_ids: set[int],
    participant_event_ids: set[int],
) -> dict[int, dict[str, Any]]:
    event_ids = [event.id for event in events]
    if not event_ids:
        return {}

    review_submitted_event_ids: set[int] = set()
    review_stmt = select(EventReview.event_id).where(
        EventReview.event_id.in_(event_ids),
        EventReview.user_id == user_id,
        EventReview.deleted_at.is_(None),
    )
    review_res = await session.execute(review_stmt)
    review_submitted_event_ids = {int(row[0]) for row in review_res.all()}

    checkout_status_by_event_id: dict[int, str] = {}
    attendance_stmt = (
        select(EventAttendanceLog)
        .where(
            EventAttendanceLog.event_id.in_(event_ids),
            EventAttendanceLog.user_id == user_id,
            EventAttendanceLog.deleted_at.is_(None),
        )
        .order_by(EventAttendanceLog.event_id.asc(), EventAttendanceLog.checked_in_at.desc(), EventAttendanceLog.id.desc())
    )
    attendance_res = await session.execute(attendance_stmt)
    for attendance in attendance_res.scalars().all():
        if attendance.event_id in checkout_status_by_event_id:
            continue
        if attendance.checked_out_at is not None or attendance.status == "CHECKED_OUT":
            checkout_status_by_event_id[int(attendance.event_id)] = "CHECKED_OUT"
        elif attendance.status == "CHECKED_IN":
            checkout_status_by_event_id[int(attendance.event_id)] = "CHECKED_IN"
        else:
            checkout_status_by_event_id[int(attendance.event_id)] = str(attendance.status)

    return {
        event_id: {
            "is_viewer_operator": event_id in operator_event_ids,
            "is_viewer_participant": event_id in participant_event_ids,
            "review_submitted": event_id in review_submitted_event_ids,
            "checkout_status": checkout_status_by_event_id.get(event_id),
        }
        for event_id in event_ids
    }


def _parse_runtime_checkout_request_data(data: str) -> EventRuntimeCheckoutSubmitRequest:
    try:
        return EventRuntimeCheckoutSubmitRequest.model_validate(json.loads(data))
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "EVENT_CHECKOUT_INVALID_DATA", "content": f"data 필드는 유효한 JSON 문자열이어야 합니다. ({exc.msg})"},
        ) from exc


def _filter_checkout_image_files(image_files: list[UploadFile] | None) -> list[UploadFile]:
    return [file for file in (image_files or []) if file and file.filename]


def _build_public_file_url(file_key: str) -> str:
    return S3FileUtil().public_file_url(file_key)


def _build_space_condition_review_url(file_key: str) -> str:
    """Return a short-lived S3 URL that APIND can fetch from its own network.

    Checkout images are private in the stage/production bucket.  The public
    display base URL can therefore return 403 to APIND even though the app can
    render the image.  This URL is used only for the server-to-server analysis
    request and is never persisted in the checkout response.
    """
    if file_key.startswith(("http://", "https://")):
        return file_key
    return S3FileUtil().generate_download_presigned_url(
        file_key,
        expires_in=SPACE_CONDITION_REVIEW_URL_TTL_SECONDS,
    )


def _s3_url_to_file_key(value: str) -> str | None:
    text = value.strip()
    if not text.startswith(("http://", "https://")):
        return text if text.startswith("files/") else None
    key = S3FileUtil().managed_url_key(text)
    return key if key and key.startswith("files/") else None


def _review_image_url_for_response(value: str) -> str:
    file_key = _s3_url_to_file_key(value)
    if file_key:
        return _build_public_file_url(file_key)
    return value.strip()


def _event_schedule_label(event: Event) -> str | None:
    if event.time_slots:
        return ", ".join(str(slot) for slot in event.time_slots if slot)
    start_time = event.start_time or ""
    end_time = event.end_time or ""
    label = f"{start_time}~{end_time}".strip("~")
    return label or None


def _event_thumbnail_url(event: Event) -> str | None:
    if event.space and getattr(event.space, "space_images", None):
        first_image = next((image for image in event.space.space_images if getattr(image, "key", None) and getattr(image, "status", "ACTIVE") == "ACTIVE"), None)
        if first_image is not None:
            return _build_public_file_url(first_image.key)
    return None


def _format_settlement_date_label(value: date | None) -> str | None:
    if value is None:
        return None
    return f"{value.strftime('%Y.%m.%d')} (이용 후 2일)"


def _settlement_scheduled_date(event: Event) -> date | None:
    window = _event_utc_window(event)
    if window is not None:
        end_date = utc_naive_to_kst_date(window[1])
        return end_date + timedelta(days=2) if end_date is not None else None
    raw_date = event.activity_end_date or event.activity_date
    if not raw_date:
        return None
    try:
        return datetime.strptime(raw_date, "%Y-%m-%d").date() + timedelta(days=2)
    except ValueError:
        return None


def _settlement_status(event: Event, payment: EventPayment) -> str:
    if event.lifecycle_status in {EVENT_LIFECYCLE_CANCELLED, EVENT_LIFECYCLE_REJECTED} or payment.status == "CANCELLED":
        return "CANCELLED"
    if _event_response_lifecycle_status(event) == EVENT_LIFECYCLE_EVENT_COMPLETED:
        return "EVENT_COMPLETED"
    if payment.status == "COMPLETED":
        return "PAYMENT_COMPLETED"
    return "PAYMENT_PENDING"


def _parse_hhmm(value: str | None) -> time | None:
    if not value:
        return None
    try:
        hour_str, minute_str = value.split(":")
        return time(hour=int(hour_str), minute=int(minute_str))
    except Exception:
        return None


def _calc_duration_hours(start_time_text: str | None, end_time_text: str | None) -> float | None:
    start_t = _parse_hhmm(start_time_text)
    end_t = _parse_hhmm(end_time_text)
    if start_t is None or end_t is None:
        return None
    start_dt = datetime.combine(date.today(), start_t)
    end_dt = datetime.combine(date.today(), end_t)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)
    hours = (end_dt - start_dt).total_seconds() / 3600.0
    return round(hours, 2)


def _format_event_review_summary(
    event: Event,
    *,
    review_count: int,
    average_rating: float | None,
    top_keywords: list[str],
    locale: str | None = None,
) -> str:
    response_locale = normalize_locale(locale)
    title = (event.title or "이 이벤트").strip()
    space_name = getattr(event.space, "name", None) or "공간"
    purpose = (event.purpose or "").strip()
    if response_locale == "en":
        base = purpose or f"{title} is an event hosted at {space_name}."
        if review_count <= 0:
            return "No reviews have been submitted yet, so a user experience summary is not available."

        keyword_text = ", ".join(top_keywords[:3]) if top_keywords else "participant experience"
        rating_text = f"an average rating of {average_rating:.1f}" if average_rating is not None else "no rating data"
        return f"Based on {review_count} participant reviews, this event has {rating_text}. Key experience keywords are {keyword_text}."

    base = purpose or f"{title}은 {space_name}에서 진행되는 이벤트입니다."
    if review_count <= 0:
        return "아직 등록된 리뷰가 없어 이용자 경험 요약은 생성되지 않았습니다."

    keyword_text = ", ".join(top_keywords[:3]) if top_keywords else "참여자 경험"
    rating_text = f"평균 {average_rating:.1f}점" if average_rating is not None else "평점 정보 없음"
    return f"{base} 참여자 리뷰 {review_count}개 기준 {rating_text}이며, 주요 경험 키워드는 {keyword_text}입니다."


def _event_review_summary_item(review: EventReview, user: User | None) -> EventReviewSummaryReviewItem:
    return EventReviewSummaryReviewItem(
        id=review.id,
        event_id=review.event_id,
        user_id=review.user_id,
        reviewer_name=(user.nickname if user and user.nickname else None),
        overall_experience_rating=review.overall_experience_rating,
        space_suitability=review.space_suitability,
        atmosphere_keywords=list(review.atmosphere_keywords or []),
        one_line_comment=review.one_line_comment,
        review_images=_review_images_for_response(review.review_images),
        space_condition_review=(
            _space_condition_review_response(review.space_condition_review)
            if review.space_condition_review is not None
            else None
        ),
        created_at=review.created_at.isoformat() if review.created_at else None,
    )


def _split_review_rows_by_reviewer_role(
    event: Event,
    review_rows: list[tuple[EventReview, User | None]],
) -> tuple[list[tuple[EventReview, User | None]], tuple[EventReview, User | None] | None]:
    proposer_id = int(event.proposer_id) if event.proposer_id is not None else None
    participant_rows: list[tuple[EventReview, User | None]] = []
    proposer_space_review_row: tuple[EventReview, User | None] | None = None
    for review, user in review_rows:
        if proposer_id is not None and int(review.user_id) == proposer_id:
            if proposer_space_review_row is None:
                proposer_space_review_row = (review, user)
            continue
        participant_rows.append((review, user))
    return participant_rows, proposer_space_review_row


def _review_user_experience_summary(
    reviews: list[EventReview],
    *,
    average_stay_hours: float | None,
) -> EventReviewUserExperienceSummary:
    review_count = len(reviews)
    average_rating = None
    positive_experience_rate = None
    if review_count:
        average_rating = round(sum(review.overall_experience_rating for review in reviews) / review_count, 1)
        positive_count = sum(1 for review in reviews if review.space_suitability == "good_fit")
        positive_experience_rate = round((positive_count / review_count) * 100, 1)

    keyword_counter: Counter[str] = Counter()
    for review in reviews:
        for keyword in review.atmosphere_keywords or []:
            if keyword:
                keyword_counter[str(keyword)] += 1
    top_keywords = [keyword for keyword, _count in keyword_counter.most_common(6)]
    return EventReviewUserExperienceSummary(
        average_rating=average_rating,
        review_count=review_count,
        positive_experience_rate=positive_experience_rate,
        average_stay_hours=average_stay_hours,
        tags=top_keywords,
    )


def _completion_related_review_status(
    event: Event,
    *,
    review_row: tuple[EventReview, User | None] | None,
    review_type: Literal["SPACE_REVIEW", "EVENT_REVIEW"],
    reviewer_user_id: int | None,
) -> EventCompletionReviewRelatedReviewStatus:
    endpoint = f"/api/events/{event.id}/review"
    if review_row is None:
        return EventCompletionReviewRelatedReviewStatus(
            review_type=review_type,
            submitted=False,
            reviewer_user_id=reviewer_user_id,
            review=None,
            can_write=True,
            can_edit=False,
            next_action="WRITE_REVIEW",
            next_endpoint=endpoint,
            next_method="POST",
        )

    review, user = review_row
    can_edit, _deadline = _can_edit_event_review(event, review)
    return EventCompletionReviewRelatedReviewStatus(
        review_type=review_type,
        submitted=True,
        reviewer_user_id=int(review.user_id),
        review=_event_review_summary_item(review, user),
        can_write=False,
        can_edit=can_edit,
        next_action="EDIT_REVIEW" if can_edit else "VIEW_REVIEW",
        next_endpoint=endpoint if can_edit else f"/api/events/{event.id}/review-summary",
        next_method="PATCH" if can_edit else "GET",
    )


def _event_rule_content_label(deliberation: EventDeliberation | None) -> str:
    if deliberation is None:
        return "이벤트: 이벤트 규칙"

    approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
    light_adjustment = approval_context.get("light_adjustment") if isinstance(approval_context.get("light_adjustment"), dict) else {}
    proposer_submission = (
        light_adjustment.get("proposer_submission")
        if isinstance(light_adjustment.get("proposer_submission"), dict)
        else {}
    )
    proposed_adjustments = proposer_submission.get("proposed_adjustments")
    owner_review = light_adjustment.get("owner_review") if isinstance(light_adjustment.get("owner_review"), dict) else {}
    selected_option = approval_context.get("selected_option") if isinstance(approval_context.get("selected_option"), dict) else {}

    has_light_adjustment = bool(proposed_adjustments) or bool(owner_review) or bool(light_adjustment.get("applied_policy"))
    has_general_adjustment = bool(selected_option)
    return "이벤트: 이벤트 조정안" if has_light_adjustment or has_general_adjustment else "이벤트: 이벤트 규칙"


def _active_space_admin_rules(space: Space | None) -> dict[str, Any]:
    if space is None:
        return {}
    rule_sets = [
        rule_set
        for rule_set in (space.space_rule_sets or [])
        if getattr(rule_set, "deleted_at", None) is None
    ]
    active_rule_set = next((rule_set for rule_set in rule_sets if getattr(rule_set, "is_active", False)), None)
    if active_rule_set is None and rule_sets:
        active_rule_set = rule_sets[0]
    admin_rules = getattr(active_rule_set, "admin_rules", None) if active_rule_set is not None else None
    return admin_rules if isinstance(admin_rules, dict) else {}


def _first_text(*values: Any) -> str | None:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str):
            text = value.strip()
            if text:
                return text
            continue
        if isinstance(value, (list, tuple, set)):
            items = [str(item).strip() for item in value if str(item).strip()]
            if items:
                return ", ".join(items)
            continue
        return str(value)
    return None


def _to_text_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, dict):
        return [str(item).strip() for item in value.values() if str(item).strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    return [text] if text else []


def _to_display_text_list(value: Any) -> list[str]:
    return display_label_list(_to_text_list(value), EQUIPMENT_LABELS)


def _format_event_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y.%m.%d")
    except ValueError:
        return value


EVENT_ADJUSTMENT_FIELD_ALIASES = {
    "event_title": "title",
    "event_name": "title",
    "이벤트명": "title",
    "이벤트_명": "title",
    "name": "title",
    "date": "activity_date",
    "event_date": "activity_date",
    "활동일": "activity_date",
    "활동_일": "activity_date",
    "활동일자": "activity_date",
    "활동_일자": "activity_date",
    "activity_date": "activity_date",
    "activity_end_date": "activity_end_date",
    "활동종료일": "activity_end_date",
    "활동_종료일": "activity_end_date",
    "start_time": "start_time",
    "시작시간": "start_time",
    "시작_시간": "start_time",
    "end_time": "end_time",
    "종료시간": "end_time",
    "종료_시간": "end_time",
    "time_slots": "time_slots",
    "opening_hours": "opening_hours",
    "이용시간": "opening_hours",
    "이용_시간": "opening_hours",
    "운영시간": "opening_hours",
    "운영_시간": "opening_hours",
    "expected_participants": "expected_participants",
    "participants": "expected_participants",
    "max_participants": "expected_participants",
    "max_capacity": "expected_participants",
    "capacity": "expected_participants",
    "참여인원": "expected_participants",
    "참여_인원": "expected_participants",
    "예상참여인원": "expected_participants",
    "예상_참여_인원": "expected_participants",
    "최대인원": "expected_participants",
    "최대_인원": "expected_participants",
    "participation_mode": "participation_mode",
    "참여방식": "participation_mode",
    "참여_방식": "participation_mode",
    "categories": "categories",
    "활동유형": "categories",
    "활동_유형": "categories",
    "equipment_types": "equipment_types",
    "사용장비": "equipment_types",
    "사용_장비": "equipment_types",
    "noise_level": "noise_level",
    "소음수준": "noise_level",
    "소음_수준": "noise_level",
    "food_policy": "food_policy",
    "음식정책": "food_policy",
    "음식_정책": "food_policy",
    "alcohol_policy": "alcohol_policy",
    "음주정책": "alcohol_policy",
    "음주_정책": "alcohol_policy",
    "special_requests": "special_requests",
    "특별요청": "special_requests",
    "특별_요청": "special_requests",
}


EVENT_ADJUSTABLE_FIELDS = {
    "title",
    "activity_date",
    "activity_end_date",
    "start_time",
    "end_time",
    "time_slots",
    "expected_participants",
    "participation_mode",
    "categories",
    "equipment_types",
    "noise_level",
    "food_policy",
    "alcohol_policy",
    "special_requests",
}


def _normalize_event_adjustment_field(raw_field: Any) -> str | None:
    key = str(raw_field or "").strip()
    if not key:
        return None
    normalized = key.lower().replace("-", "_").replace(" ", "_")
    return EVENT_ADJUSTMENT_FIELD_ALIASES.get(normalized, normalized if normalized in EVENT_ADJUSTABLE_FIELDS else None)


def _event_adjustment_value(item: dict[str, Any]) -> Any:
    for key in ("proposed_value", "adjusted", "value", "proposed", "new_value"):
        if key in item:
            value = item.get(key)
            if value is not None and not (isinstance(value, str) and not value.strip()):
                return value
    return None


def _split_opening_hours(value: Any) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    if isinstance(value, dict):
        return _first_text(value.get("start_time"), value.get("start")), _first_text(value.get("end_time"), value.get("end"))
    text = str(value).strip()
    if not text:
        return None, None
    match = re.search(r"(\d{1,2}:\d{2})\s*(?:~|-|–|—|부터|to)\s*(\d{1,2}:\d{2})", text)
    if not match:
        return None, None
    return match.group(1), match.group(2)


def _coerce_adjusted_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        match = re.search(r"\d+", str(value))
        return int(match.group(0)) if match else None


def _light_approved_adjustments(deliberation: EventDeliberation | None) -> list[dict[str, Any]]:
    if deliberation is None:
        return []
    approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
    light_adjustment = approval_context.get("light_adjustment") if isinstance(approval_context.get("light_adjustment"), dict) else {}
    applied_policy = light_adjustment.get("applied_policy") if isinstance(light_adjustment.get("applied_policy"), dict) else {}
    if isinstance(applied_policy.get("approved_adjustments"), list):
        return [item for item in applied_policy["approved_adjustments"] if isinstance(item, dict)]
    owner_review = light_adjustment.get("owner_review") if isinstance(light_adjustment.get("owner_review"), dict) else {}
    proposer_submission = light_adjustment.get("proposer_submission") if isinstance(light_adjustment.get("proposer_submission"), dict) else {}
    if owner_review.get("decision") == "approve" and isinstance(proposer_submission.get("proposed_adjustments"), list):
        return [item for item in proposer_submission["proposed_adjustments"] if isinstance(item, dict)]
    return []


def _general_selected_adjustments(deliberation: EventDeliberation | None) -> list[dict[str, Any]]:
    if deliberation is None:
        return []
    approval_context = deliberation.approval_context if isinstance(deliberation.approval_context, dict) else {}
    selected = approval_context.get("selected_option") if isinstance(approval_context.get("selected_option"), dict) else {}
    selected_option = str(selected.get("option") or "").strip().lower()
    if selected_option not in {"a", "b"}:
        return []
    deliberate_wrap = approval_context.get("api_and_d_deliberate") if isinstance(approval_context.get("api_and_d_deliberate"), dict) else {}
    response_body = deliberate_wrap.get("response_body") if isinstance(deliberate_wrap.get("response_body"), dict) else {}
    option_body = response_body.get(f"option_{selected_option}") if isinstance(response_body.get(f"option_{selected_option}"), dict) else {}
    adjustments = option_body.get("adjustments")
    return [item for item in adjustments if isinstance(item, dict)] if isinstance(adjustments, list) else []


def _adjusted_event_values(event: Event, deliberation: EventDeliberation | None) -> dict[str, Any]:
    values: dict[str, Any] = {
        "title": event.title,
        "activity_date": event.activity_date,
        "activity_end_date": event.activity_end_date,
        "start_time": event.start_time,
        "end_time": event.end_time,
        "time_slots": event.time_slots,
        "expected_participants": event.expected_participants,
        "participation_mode": event.participation_mode,
        "categories": event.categories,
        "equipment_types": event.equipment_types,
        "noise_level": event.noise_level,
        "food_policy": event.food_policy,
        "alcohol_policy": event.alcohol_policy,
        "special_requests": event.special_requests,
    }
    for item in [*_light_approved_adjustments(deliberation), *_general_selected_adjustments(deliberation)]:
        raw_field = item.get("field_key") or item.get("field") or item.get("key") or item.get("label") or item.get("title")
        field = _normalize_event_adjustment_field(raw_field)
        value = _event_adjustment_value(item)
        if field is None or value is None:
            continue
        if field == "opening_hours":
            adjusted_start, adjusted_end = _split_opening_hours(value)
            if adjusted_start:
                values["start_time"] = adjusted_start
            if adjusted_end:
                values["end_time"] = adjusted_end
            continue
        if field == "expected_participants":
            adjusted_count = _coerce_adjusted_int(value)
            if adjusted_count is not None:
                values[field] = adjusted_count
            continue
        values[field] = value
    return values


def _format_event_participation_time(event: Event, adjusted_event: dict[str, Any] | None = None) -> str:
    values = adjusted_event or {}
    start_date = _format_event_date(values.get("activity_date") or event.activity_date)
    raw_end_date = values.get("activity_end_date") if "activity_end_date" in values else event.activity_end_date
    end_date = _format_event_date(raw_end_date) if raw_end_date else start_date
    start_time = values.get("start_time") or event.start_time or ""
    end_time = values.get("end_time") or event.end_time or ""
    if start_date and start_time and end_time:
        if end_date and end_date != start_date:
            return f"{start_date} {start_time} - {end_date} {end_time}"
        return f"{start_date} {start_time} - {end_time}"
    if start_date:
        return start_date
    return "이벤트 일정 확인 필요"


def _entry_method_label(value: Any) -> str:
    return normalize_entry_method_label(value)


def _build_entry_method_text(space: Space | None, admin_rules: dict[str, Any]) -> str:
    entry_method = _entry_method_label(
        _first_text(
            admin_rules.get("entry_method"),
            admin_rules.get("entryMethod"),
            getattr(space, "entry_method", None),
        )
    )
    if entry_method == "별도 안내":
        return "\n".join(
            [
                "별도 안내",
                "참여가 확정된 후, 이벤트 시작 24시간 이내에 앱 알림으로 출입 안내가 제공됩니다.",
                "민감한 출입 정보는 참여 신청 단계에서는 공개되지 않습니다.",
            ]
        )
    return entry_method


def _build_noise_rule_text(space: Space | None, admin_rules: dict[str, Any]) -> str:
    noise_obj = admin_rules.get("noise") if isinstance(admin_rules.get("noise"), dict) else {}
    noise_settings = getattr(space, "noise_settings", None) if space is not None else None
    noise_settings = noise_settings if isinstance(noise_settings, dict) else {}
    policy = _first_text(
        admin_rules.get("noise_policy"),
        admin_rules.get("noisePolicy"),
        admin_rules.get("noise_rules"),
        noise_obj.get("policy"),
        noise_settings.get("policy"),
    )
    if policy:
        return policy
    restricted_equipment: list[str] = []
    for raw_value in (
        admin_rules.get("restricted_equipment"),
        admin_rules.get("restricted_devices"),
        admin_rules.get("restricted_equipment_types"),
        noise_obj.get("restricted_equipment"),
        noise_settings.get("restricted_equipment"),
    ):
        restricted_equipment = _to_display_text_list(raw_value)
        if restricted_equipment:
            break
    if restricted_equipment:
        return f"{', '.join(restricted_equipment)} 사용은 사전 허가가 필요합니다."
    allowed_decibel = _first_text(admin_rules.get("allowed_decibel"), noise_obj.get("allowed_decibel"), noise_settings.get("allowed_decibel"))
    quiet_hours = _first_text(admin_rules.get("quiet_hours"), noise_obj.get("quiet_hours"), noise_settings.get("quiet_hours"))
    if allowed_decibel and quiet_hours:
        return f"{allowed_decibel}dB 이하, 조용한 시간 {quiet_hours} 기준을 준수해야 합니다."
    if allowed_decibel:
        return f"{allowed_decibel}dB 이하 기준을 준수해야 합니다."
    if quiet_hours:
        return f"조용한 시간 {quiet_hours} 기준을 준수해야 합니다."
    return "공간에 등록된 소음 기준을 준수합니다."


def _build_cleanup_rule_text(space: Space | None, admin_rules: dict[str, Any]) -> str:
    management_settings = getattr(space, "management_settings", None) if space is not None else None
    management_settings = management_settings if isinstance(management_settings, dict) else {}
    cleanup_policy = _first_text(
        admin_rules.get("cleanup_policy"),
        admin_rules.get("cleanupPolicy"),
        admin_rules.get("cleanup_rules"),
        admin_rules.get("post_use_cleanup"),
        management_settings.get("cleanup_policy"),
    )
    if cleanup_policy:
        return cleanup_policy
    cleanup_items: list[str] = []
    for raw_value in (
        admin_rules.get("cleanup_items"),
        admin_rules.get("cleanupItems"),
        admin_rules.get("cleanup_equipment"),
        management_settings.get("cleanup_items"),
    ):
        cleanup_items = _to_text_list(raw_value)
        if cleanup_items:
            break
    if cleanup_items:
        return f"사용 후 {' 및 '.join(cleanup_items)}가 필요합니다."
    return "사용 후 쓰레기 분리수거 및 원상복구가 필요합니다."


def _build_space_participation_rule_content(event: Event, adjusted_event: dict[str, Any] | None = None) -> str:
    space = event.space
    admin_rules = _active_space_admin_rules(space)
    location = _first_text(getattr(space, "address", None), getattr(space, "name", None)) or "장소 확인 필요"
    return "\n\n".join(
        [
            f"이용시간\n{_format_event_participation_time(event, adjusted_event)}",
            f"장소\n{location}",
            f"출입방법\n{_build_entry_method_text(space, admin_rules)}",
            f"소음 기준\n{_build_noise_rule_text(space, admin_rules)}",
            f"정리 기준\n{_build_cleanup_rule_text(space, admin_rules)}",
        ]
    )


def _build_event_participation_rule_content(
    event: Event,
    deliberation: EventDeliberation | None,
    adjusted_event: dict[str, Any] | None = None,
) -> str:
    values = adjusted_event or {}
    items = [
        f"이벤트명\n{values.get('title') or event.title}",
        f"참여 인원\n최대 {int(values.get('expected_participants') or event.expected_participants or 0)}명",
    ]
    categories = _to_text_list(values.get("categories") if "categories" in values else event.categories)
    if categories:
        items.append(f"활동 유형\n{', '.join(categories)}")
    equipment = _to_text_list(values.get("equipment_types") if "equipment_types" in values else event.equipment_types)
    if equipment:
        items.append(f"사용 장비\n{', '.join(equipment)}")
    food_policy = _first_text(values.get("food_policy") if "food_policy" in values else event.food_policy)
    alcohol_policy = _first_text(values.get("alcohol_policy") if "alcohol_policy" in values else event.alcohol_policy)
    if food_policy or alcohol_policy:
        items.append(f"식음료/음주\n음식: {food_policy or '미등록'} / 음주: {alcohol_policy or '미등록'}")
    special_requests = _first_text(values.get("special_requests") if "special_requests" in values else event.special_requests)
    if special_requests:
        items.append(f"특별 요청\n{special_requests}")
    items.append(f"확정 규칙\n{_event_rule_content_label(deliberation)}을 확인하고 준수합니다.")
    return "\n\n".join(items)


def _participation_rule_content_for_term(
    term: Term,
    event: Event,
    deliberation: EventDeliberation | None,
    adjusted_event: dict[str, Any] | None = None,
) -> str:
    if term.term_key == "event_participation_space_rules":
        return _build_space_participation_rule_content(event, adjusted_event)
    if term.term_key == "event_participation_event_rules":
        return _build_event_participation_rule_content(event, deliberation, adjusted_event)
    return term.content


def _event_utc_window(event: Event) -> tuple[datetime, datetime] | None:
    if event.activity_start_at and event.activity_end_at:
        return event.activity_start_at, event.activity_end_at
    return event_window_from_legacy_kst(
        event.activity_date,
        event.start_time,
        event.activity_end_date,
        event.end_time,
    )


def _format_event_window_kst(window: tuple[datetime, datetime]) -> str:
    start_at, end_at = window
    start_kst = start_at.replace(tzinfo=UTC).astimezone(KST)
    end_kst = end_at.replace(tzinfo=UTC).astimezone(KST)
    if start_kst.date() == end_kst.date():
        return f"{start_kst.strftime('%H:%M')}~{end_kst.strftime('%H:%M')}"
    return f"{start_kst.strftime('%Y.%m.%d %H:%M')}~{end_kst.strftime('%Y.%m.%d %H:%M')}"


def _event_windows_overlap(left: tuple[datetime, datetime], right: tuple[datetime, datetime]) -> bool:
    return left[0] < right[1] and right[0] < left[1]


def _parse_break_time_value(value: Any) -> time | None:
    if value is None:
        return None
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r"(\d{1,2}):(\d{2})", text)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return time(hour, minute)


def _normalize_break_time_items(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    if isinstance(value, str):
        ranges = re.findall(r"(\d{1,2}:\d{2})\s*(?:~|-|–|—|to)\s*(\d{1,2}:\d{2})", value, flags=re.IGNORECASE)
        if ranges:
            return [{"start": start, "end": end} for start, end in ranges]
        return [{"start": value}]
    return []


def _space_break_time_notice(space: Space | None, default_message: str, *, locale: str | None = None) -> str:
    if normalize_locale(locale) == "en":
        return default_message
    admin_rules = _active_space_admin_rules(space)
    notice = _first_text(
        admin_rules.get("break_time_notice"),
        admin_rules.get("breakTimeNotice"),
        admin_rules.get("reservation_unavailable_message"),
        admin_rules.get("reservationUnavailableMessage"),
    )
    if notice:
        return notice

    break_times = _normalize_break_time_items(admin_rules.get("break_times") or admin_rules.get("breakTimes"))
    for raw_item in break_times:
        if not isinstance(raw_item, dict):
            continue
        notice = _first_text(
            raw_item.get("notice"),
            raw_item.get("message"),
            raw_item.get("reservation_unavailable_message"),
            raw_item.get("reservationUnavailableMessage"),
        )
        if notice:
            return notice
    return default_message


def _iter_space_break_time_windows(space: Space | None, event_window: tuple[datetime, datetime]) -> list[tuple[datetime, datetime]]:
    if space is None:
        return []
    rule_sets = [
        rule_set
        for rule_set in (getattr(space, "space_rule_sets", None) or [])
        if getattr(rule_set, "deleted_at", None) is None
    ]
    active_rule_set = next((rule_set for rule_set in rule_sets if getattr(rule_set, "is_active", False)), None)
    if active_rule_set is None and rule_sets:
        active_rule_set = rule_sets[0]
    if active_rule_set is None:
        return []
    admin_rules = getattr(active_rule_set, "admin_rules", None)
    if not isinstance(admin_rules, dict):
        return []
    break_times = _normalize_break_time_items(admin_rules.get("break_times") or admin_rules.get("breakTimes"))

    event_start_kst = event_window[0].replace(tzinfo=UTC).astimezone(KST)
    event_end_kst = event_window[1].replace(tzinfo=UTC).astimezone(KST)
    days = (event_end_kst.date() - event_start_kst.date()).days
    candidate_dates = [event_start_kst.date() + timedelta(days=offset) for offset in range(max(days, 0) + 1)]
    windows: list[tuple[datetime, datetime]] = []
    for raw_item in break_times:
        item = raw_item if isinstance(raw_item, dict) else {"start": raw_item}
        start_value = item.get("start") or item.get("start_time") or item.get("startTime") or item.get("from")
        end_value = item.get("end") or item.get("end_time") or item.get("endTime") or item.get("to")
        start_time = _parse_break_time_value(start_value)
        end_time = _parse_break_time_value(end_value)
        if start_time is None or end_time is None:
            continue
        for local_date in candidate_dates:
            start_local = datetime.combine(local_date, start_time, tzinfo=KST)
            end_local_date = local_date + timedelta(days=1) if end_time <= start_time else local_date
            end_local = datetime.combine(end_local_date, end_time, tzinfo=KST)
            windows.append(
                (
                    start_local.astimezone(UTC).replace(tzinfo=None),
                    end_local.astimezone(UTC).replace(tzinfo=None),
                )
            )
    return windows


def _space_break_time_conflict_window(space: Space | None, event: Event) -> tuple[datetime, datetime] | None:
    event_window = _event_utc_window(event)
    if event_window is None:
        return None
    for break_window in _iter_space_break_time_windows(space, event_window):
        if _event_windows_overlap(event_window, break_window):
            return break_window
    return None


async def _find_space_time_conflicting_event(
    session: AsyncSession,
    event: Event,
    *,
    exclude_event_id: int | None = None,
) -> Event | None:
    window = _event_utc_window(event)
    if window is None:
        return None
    conditions = [
        Event.deleted_at.is_(None),
        Event.space_id == event.space_id,
        Event.lifecycle_status.in_(EVENT_SPACE_TIME_BLOCKING_LIFECYCLE_STATUSES),
        Event.activity_start_at.is_not(None),
        Event.activity_end_at.is_not(None),
        Event.activity_start_at < window[1],
        Event.activity_end_at > window[0],
    ]
    if exclude_event_id is not None:
        conditions.append(Event.id != exclude_event_id)
    result = await session.execute(
        select(Event)
        .where(*conditions)
        .order_by(Event.activity_start_at.asc(), Event.id.asc())
        .limit(1)
    )
    conflict = result.scalar_one_or_none()
    if conflict is not None:
        return conflict

    fallback_conditions = [
        Event.deleted_at.is_(None),
        Event.space_id == event.space_id,
        Event.lifecycle_status.in_(EVENT_SPACE_TIME_BLOCKING_LIFECYCLE_STATUSES),
        or_(Event.activity_start_at.is_(None), Event.activity_end_at.is_(None)),
        Event.activity_date <= (event.activity_end_date or event.activity_date),
        or_(Event.activity_end_date.is_(None), Event.activity_end_date >= event.activity_date),
    ]
    if exclude_event_id is not None:
        fallback_conditions.append(Event.id != exclude_event_id)
    fallback_result = await session.execute(
        select(Event)
        .where(*fallback_conditions)
        .order_by(Event.activity_date.asc(), Event.id.asc())
    )
    for candidate in fallback_result.scalars().all():
        candidate_window = _event_utc_window(candidate)
        if candidate_window is not None and _event_windows_overlap(window, candidate_window):
            return candidate
    return None


async def _raise_if_space_time_conflict(
    session: AsyncSession,
    event: Event,
    *,
    exclude_event_id: int | None = None,
    space: Space | None = None,
    locale: str | None = None,
) -> None:
    response_locale = normalize_locale(locale)
    conflict_space = space or getattr(event, "space", None)
    break_window = _space_break_time_conflict_window(conflict_space, event)
    if break_window is not None:
        window_label = _format_event_window_kst(break_window)
        default_message = (
            f"{window_label} is a break time."
            if response_locale == "en"
            else f"{window_label}은 브레이크 타임입니다."
        )
        message = _space_break_time_notice(conflict_space, default_message, locale=response_locale)
        raise HTTPException(
            status_code=409,
            detail={
                "code": "EVENT_SPACE_BREAK_TIME_CONFLICT",
                "content": message,
                "conflict_message": message,
                "break_time_label": window_label,
            },
        )

    conflict = await _find_space_time_conflicting_event(session, event, exclude_event_id=exclude_event_id)
    if conflict is None:
        return
    conflict_window = _event_utc_window(conflict)
    window_label = _format_event_window_kst(conflict_window) if conflict_window else "해당 시간"
    message = (
        f"{window_label} is already reserved."
        if response_locale == "en"
        else f"{window_label}은 예약이 되어있습니다."
    )
    raise HTTPException(
        status_code=409,
        detail={
            "code": "EVENT_SPACE_TIME_CONFLICT",
            "content": message,
            "conflict_message": message,
            "conflicting_event_id": conflict.id,
            "conflicting_event_title": conflict.title,
            "reserved_time_label": window_label,
        },
    )


def _event_duplicate_key(event: Event) -> tuple[Any, ...]:
    window = _event_utc_window(event)
    if window is not None:
        start_key, end_key = window
    else:
        start_key = f"{event.activity_date or ''} {event.start_time or ''}".strip()
        end_key = f"{event.activity_end_date or event.activity_date or ''} {event.end_time or ''}".strip()
    return (
        int(event.space_id),
        int(event.proposer_id),
        (event.title or "").strip().lower(),
        start_key,
        end_key,
    )


def _event_dedupe_rank(event: Event) -> tuple[int, datetime, int]:
    lifecycle_rank = {
        EVENT_LIFECYCLE_EVENT_IN_PROGRESS: 90,
        EVENT_LIFECYCLE_PAYMENT_COMPLETED: 80,
        EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS: 70,
        EVENT_LIFECYCLE_PAYMENT_PENDING: 60,
        EVENT_LIFECYCLE_APPROVED: 50,
        EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS: 45,
        EVENT_LIFECYCLE_LIGHT_DELIBERATION_REQUIRED: 40,
        EVENT_LIFECYCLE_GENERAL_DELIBERATION_REQUIRED: 40,
        EVENT_LIFECYCLE_POLICY_UNDER_REVIEW: 30,
        EVENT_LIFECYCLE_PROPOSED: 20,
        EVENT_LIFECYCLE_EVENT_COMPLETED: 10,
        EVENT_LIFECYCLE_EXPIRED_UNPAID: 0,
        EVENT_LIFECYCLE_CANCELLED: -10,
        EVENT_LIFECYCLE_REJECTED: -10,
        EVENT_LIFECYCLE_FAILED: -10,
    }.get(event.lifecycle_status or "", 0)
    return (lifecycle_rank, event.created_at or datetime.min, int(event.id or 0))


def _dedupe_events_by_identity(events: list[Event]) -> list[Event]:
    selected: dict[tuple[Any, ...], Event] = {}
    for event in events:
        key = _event_duplicate_key(event)
        current = selected.get(key)
        if current is None or _event_dedupe_rank(event) > _event_dedupe_rank(current):
            selected[key] = event
    return list(selected.values())


async def _find_recent_duplicate_event(
    session: AsyncSession,
    event: Event,
    *,
    within_minutes: int = 10,
) -> Event | None:
    window = _event_utc_window(event)
    created_after = datetime.utcnow() - timedelta(minutes=within_minutes)
    conditions = [
        Event.deleted_at.is_(None),
        func.coalesce(Event.lifecycle_status, "").notin_(
            EVENT_JOIN_BLOCKED_LIFECYCLE_STATUSES
            | {EVENT_LIFECYCLE_PAYMENT_COMPLETED, EVENT_LIFECYCLE_EVENT_IN_PROGRESS}
        ),
        func.lower(Event.status).notin_({"cancelled", "rejected", "failed", "payment_completed", "event_completed"}),
        ~Event.payments.any(
            (EventPayment.deleted_at.is_(None)) & (EventPayment.status == "COMPLETED")
        ),
        Event.proposer_id == event.proposer_id,
        Event.space_id == event.space_id,
        Event.title == event.title,
        Event.created_at >= created_after,
    ]
    if window is not None:
        conditions.extend([Event.activity_start_at == window[0], Event.activity_end_at == window[1]])
    else:
        conditions.extend(
            [
                Event.activity_date == event.activity_date,
                Event.activity_end_date == event.activity_end_date,
                Event.start_time == event.start_time,
                Event.end_time == event.end_time,
            ]
        )
    result = await session.execute(
        select(Event)
        .where(*conditions)
        .options(selectinload(Event.payments), selectinload(Event.deliberation))
        .order_by(Event.created_at.desc(), Event.id.desc())
        .limit(5)
    )
    candidates = list(result.scalars().unique().all())
    if not candidates:
        return None
    return sorted(candidates, key=_event_dedupe_rank, reverse=True)[0]


def _apply_event_request_utc_window(
    event: Event,
    request: EventProposalRequest | EventProposalPatchRequest,
    *,
    locale: str | None = None,
    keep_unspecified: bool = False,
) -> None:
    first_day = parse_date(event.activity_date)
    last_day = parse_date(event.activity_end_date) if event.activity_end_date else first_day
    start_time = parse_hhmm(event.start_time)
    end_time = parse_hhmm(event.end_time)
    if (
        first_day is None or last_day is None or last_day < first_day
        or (event.start_time and start_time is None)
        or (event.end_time and end_time is None)
    ):
        raise HTTPException(422, detail={
            "code": "INVALID_EVENT_SCHEDULE",
            "content": "Check the reservation dates and times." if locale == "en" else "예약 시작·종료 날짜와 시간을 확인해 주세요.",
        })

    # A multi-day reservation repeats the same hours on each selected day.
    end_day = last_day
    if start_time is not None and end_time is not None and end_time <= start_time:
        end_day += timedelta(days=1)
    legacy_start = local_date_time_to_utc_naive(first_day, start_time, default_time=time.min)
    legacy_end = local_date_time_to_utc_naive(end_day, end_time, default_time=time(23, 59, 59))
    explicit_start = parse_iso_datetime_to_utc_naive(request.activity_start_at, assume_tz=KST)
    explicit_end = parse_iso_datetime_to_utc_naive(request.activity_end_at, assume_tz=KST)
    start_at = explicit_start or (event.activity_start_at if keep_unspecified else None) or legacy_start
    end_at = explicit_end or (event.activity_end_at if keep_unspecified else None) or legacy_end
    start_kst, end_kst = utc_naive_to_kst(start_at), utc_naive_to_kst(end_at)
    # Timestamp-only clients can express a single overnight booking without legacy times.
    allowed_end_days = {end_day}
    if end_time is None and first_day == last_day:
        allowed_end_days.add(last_day + timedelta(days=1))
    if (
        start_kst.date() != first_day
        or end_kst.date() not in allowed_end_days
        or (start_time is not None and start_kst.time() != start_time)
        or (end_time is not None and end_kst.time() != end_time)
        or end_at <= start_at
    ):
        raise HTTPException(422, detail={
            "code": "EVENT_SCHEDULE_MISMATCH",
            "content": (
                "The selected date and time do not match the reservation schedule."
                if locale == "en" else "선택한 날짜·시간과 예약 시작·종료 일시가 일치하지 않습니다. 일정을 다시 확인해 주세요."
            ),
        })
    event.activity_start_at, event.activity_end_at = start_at, end_at


def _raise_if_event_starts_in_past(event: Event, *, now_dt: datetime | None = None, locale: str | None = None) -> None:
    window = _event_utc_window(event)
    if window is None:
        return
    now = now_dt or _now_utc_naive()
    if window[0] > now:
        return
    start_kst = window[0].replace(tzinfo=UTC).astimezone(KST)
    response_locale = normalize_locale(locale)
    content = (
        f"Events cannot be registered for a past time. Please select a time after {start_kst.strftime('%Y-%m-%d %H:%M')} KST."
        if response_locale == "en"
        else "이미 지난 시간으로는 이벤트를 등록할 수 없습니다. KST 기준 현재 이후 시간을 선택해 주세요."
    )
    raise HTTPException(
        status_code=400,
        detail={
            "code": "EVENT_START_TIME_ALREADY_PAST",
            "content": content,
            "event_start_at": window[0].isoformat(),
            "event_start_kst": start_kst.strftime("%Y-%m-%d %H:%M"),
        },
    )


async def _enqueue_event_entry_notice_if_needed(
    db: AsyncSession,
    *,
    event: Event,
    user_id: int,
) -> None:
    await enqueue_event_entry_notice_if_needed(db, event=event, user_id=user_id)


async def _cancel_scheduled_event_entry_notice(
    db: AsyncSession,
    *,
    event_id: int,
    user_id: int,
    cancelled_at: datetime,
) -> None:
    await cancel_scheduled_event_entry_notices(
        db,
        event_id=event_id,
        user_id=user_id,
        cancelled_at=cancelled_at,
        reason="CANCELLED_EVENT_PARTICIPATION",
    )


async def _load_event_participation_rules(
    db: AsyncSession,
    event: Event,
    deliberation: EventDeliberation | None = None,
    adjusted_event: dict[str, Any] | None = None,
    locale: str | None = None,
) -> list[EventParticipationRuleItem]:
    response_locale = normalize_locale(locale)
    stmt = (
        select(Term)
        .where(
            Term.deleted_at.is_(None),
            Term.is_active.is_(True),
            Term.term_type == EVENT_PARTICIPATION_TERM_TYPE,
        )
        .order_by(Term.sort_order.asc(), Term.id.asc())
    )
    all_terms = list((await db.execute(stmt)).scalars().all())
    localized_terms = [term for term in all_terms if normalize_locale(term.locale) == response_locale]
    if not localized_terms and response_locale != "ko":
        localized_terms = [term for term in all_terms if normalize_locale(term.locale) == "ko"]
    term_rows = localized_terms or all_terms
    if deliberation is None:
        deliberation = (
            await db.execute(
                select(EventDeliberation)
                .where(EventDeliberation.event_id == event.id, EventDeliberation.deleted_at.is_(None))
            )
        ).scalar_one_or_none()
    if adjusted_event is None:
        adjusted_event = _adjusted_event_values(event, deliberation)
    if term_rows:
        return [
            EventParticipationRuleItem(
                term_id=int(term.id),
                title=str(_event_display_text(term.title, response_locale)),
                content=_localize_event_runtime_text(_participation_rule_content_for_term(term, event, deliberation, adjusted_event), response_locale) or "",
                is_required=bool(term.is_required),
                sort_order=int(term.sort_order or 0),
            )
            for term in term_rows
        ]

    # Fallback: term 시드 데이터가 없는 환경에서도 EVENT-A-01 화면이 동작하도록 기본 항목 제공
    return [
        EventParticipationRuleItem(
            term_id=0,
            title=str(_event_display_text("공간 이용 수칙 및 안전 수칙을 확인했습니다.", response_locale)),
            content=_localize_event_runtime_text(_build_space_participation_rule_content(event, adjusted_event), response_locale) or "",
            is_required=True,
            sort_order=0,
        ),
        EventParticipationRuleItem(
            term_id=0,
            title=str(_event_display_text("이벤트 운영 규칙 및 정리 규칙을 확인했습니다.", response_locale)),
            content=_localize_event_runtime_text(_build_event_participation_rule_content(event, deliberation, adjusted_event), response_locale) or "",
            is_required=True,
            sort_order=1,
        ),
    ]


def _risk_analysis_credit_options(event: Event) -> dict[str, bool]:
    risk_result = event.risk_assess_result if isinstance(event.risk_assess_result, dict) else {}
    options = risk_result.get("credit_options") if isinstance(risk_result.get("credit_options"), dict) else {}
    return {
        "self_assessment_credit_opt_in": bool(options.get("self_assessment_credit_opt_in", False)),
        "peer_verification_credit_opt_in": bool(options.get("peer_verification_credit_opt_in", False)),
    }


def _set_risk_analysis_credit_options(event: Event, *, self_assessment_credit_opt_in: bool | None = None, peer_verification_credit_opt_in: bool | None = None) -> None:
    risk_result = dict(event.risk_assess_result or {}) if isinstance(event.risk_assess_result, dict) else {}
    options = dict(risk_result.get("credit_options") or {}) if isinstance(risk_result.get("credit_options"), dict) else {}
    if self_assessment_credit_opt_in is not None:
        options["self_assessment_credit_opt_in"] = bool(self_assessment_credit_opt_in)
    if peer_verification_credit_opt_in is not None:
        options["peer_verification_credit_opt_in"] = bool(peer_verification_credit_opt_in)
    risk_result["credit_options"] = options
    event.risk_assess_result = risk_result


def _build_event_risk_analysis_result(
    event: Event,
    proposer: User,
    *,
    payment_id: int | None = None,
    locale: str | None = None,
) -> EventRiskAnalysisResultResponse:
    response_locale = normalize_locale(locale)
    risk_result = event.risk_assess_result if isinstance(event.risk_assess_result, dict) else {}
    risk_score = risk_result.get("risk_score")
    safety_score = risk_result.get("safety_score")
    try:
        risk_score_value = float(risk_score) if risk_score is not None else None
    except (TypeError, ValueError):
        risk_score_value = None
    try:
        safety_score_value = float(safety_score) if safety_score is not None else None
    except (TypeError, ValueError):
        safety_score_value = None
    if safety_score_value is None and risk_score_value is not None:
        safety_score_value = round(max(0.0, 100.0 - risk_score_value), 1)
    display_score = safety_score_value if safety_score_value is not None else 0.0

    credit_options = _risk_analysis_credit_options(event)
    next_step, next_step_endpoint, next_step_method = _event_next_step_hint(event, payment_id=payment_id)
    peer_status = "NOT_REQUIRED"
    peer_label = _pick_locale_text(response_locale, "피어 보증 불필요", "Peer endorsement not required")
    is_general_deliberation_flow = event.status in {"need_deliberation", "deliberation_requested"} and (
        (event.proposal_check_status or "").upper() == "GENERAL_DELIBERATION"
    )
    if is_general_deliberation_flow and event.deliberation is not None:
        if event.deliberation.status == "COMPLETED":
            peer_status = "COMPLETED"
            peer_label = _pick_locale_text(response_locale, "피어 보증 완료", "Peer endorsement completed")
        else:
            peer_status = "PENDING"
            peer_label = _pick_locale_text(response_locale, "피어 보증 진행중", "Peer endorsement in progress")

    user_score = float(getattr(proposer, "score", 0.0) or 0.0)
    if user_score >= 70:
        manner_summary_label = _pick_locale_text(response_locale, "과거 매너 온도 우수", "Strong past manner record")
    elif user_score >= 40:
        manner_summary_label = _pick_locale_text(response_locale, "과거 매너 온도 보통", "Average past manner record")
    else:
        manner_summary_label = _pick_locale_text(response_locale, "과거 매너 온도 주의", "Manner record needs attention")

    penalty_count = 0
    return EventRiskAnalysisResultResponse(
        event_id=event.id,
        event_title=event.title,
        space_name=event.space.name if event.space else "",
        effective_event_status=_event_response_effective_status(event),
        next_step=next_step,  # type: ignore[arg-type]
        next_step_endpoint=next_step_endpoint,
        next_step_method=next_step_method,  # type: ignore[arg-type]
        schedule_label=_event_schedule_label(event),
        thumbnail_url=_event_thumbnail_url(event),
        display_score=display_score,
        risk_score=risk_score_value,
        safety_score=safety_score_value,
        risk_class=str(risk_result.get("risk_class")) if risk_result.get("risk_class") else None,
        peer_endorsement_status=peer_status,
        peer_endorsement_label=peer_label,
        description=_pick_locale_text(
            response_locale,
            "사용자님의 신뢰 기록과 이용 조건을 기준으로 추가 보증 없이 예약을 진행할 수 있습니다. 보증을 추가하면 더 좋은 조건을 받을 수 있어요.",
            "Based on your trust record and usage conditions, you can proceed with the reservation without additional endorsement. Adding an endorsement may help you receive better terms.",
        ),
        manner_summary_label=manner_summary_label,
        penalty_count=penalty_count,
        penalty_summary_label=_pick_locale_text(response_locale, f"규칙 위반 {penalty_count}건", f"Rule violations {penalty_count}"),
        self_assessment_credit_opt_in=credit_options["self_assessment_credit_opt_in"],
        peer_verification_credit_opt_in=credit_options["peer_verification_credit_opt_in"],
    )


async def _upload_checkout_image_files(image_files: list[UploadFile], user_id: int) -> list[dict[str, Any]]:
    s3 = S3FileUtil()
    uploaded_items: list[dict[str, Any]] = []
    try:
        for index, image_file in enumerate(image_files):
            content_type = (image_file.content_type or "").lower()
            if content_type and content_type not in ALLOWED_CHECKOUT_IMAGE_TYPES:
                raise HTTPException(status_code=400, detail=f"체크아웃 사진 허용 형식: {', '.join(sorted(ALLOWED_CHECKOUT_IMAGE_TYPES))}")
            body = await image_file.read()
            if len(body) > MAX_CHECKOUT_IMAGE_SIZE:
                raise HTTPException(status_code=400, detail="체크아웃 사진은 파일당 15MB 이하만 업로드할 수 있습니다.")
            file_key = s3.generate_file_key(image_file.filename or f"checkout_image_{index}", "event_checkout", str(user_id))
            result = s3.upload_file_bytes(file_key, body, image_file.content_type or "image/jpeg")
            uploaded_items.append({"key": result["file_key"], "url": result["url"], "sort": index})
        return uploaded_items
    except Exception:
        for item in uploaded_items:
            try:
                s3.delete_file(item["key"])
            except Exception:
                logger.warning("체크아웃 이미지 업로드 실패 후 정리 실패: key=%s", item["key"])
        raise


def _cleanup_uploaded_checkout_items(uploaded_items: list[dict[str, Any]]) -> None:
    if not uploaded_items:
        return
    s3 = S3FileUtil()
    for item in uploaded_items:
        try:
            s3.delete_file(item["key"])
        except Exception:
            logger.warning("체크아웃 이미지 업로드 롤백 실패: key=%s", item["key"])


async def _upload_review_image_files(image_files: list[UploadFile], user_id: int) -> list[dict[str, Any]]:
    if len(image_files) > MAX_REVIEW_IMAGE_COUNT:
        raise HTTPException(status_code=400, detail=f"리뷰 사진은 최대 {MAX_REVIEW_IMAGE_COUNT}장까지 업로드할 수 있습니다.")
    s3 = S3FileUtil()
    uploaded_items: list[dict[str, Any]] = []
    try:
        for index, image_file in enumerate(image_files):
            content_type = (image_file.content_type or "").lower()
            if content_type and content_type not in ALLOWED_CHECKOUT_IMAGE_TYPES:
                raise HTTPException(status_code=400, detail=f"리뷰 사진 허용 형식: {', '.join(sorted(ALLOWED_CHECKOUT_IMAGE_TYPES))}")
            body = await image_file.read()
            if len(body) > MAX_CHECKOUT_IMAGE_SIZE:
                raise HTTPException(status_code=400, detail="리뷰 사진은 파일당 15MB 이하만 업로드할 수 있습니다.")
            file_key = s3.generate_file_key(image_file.filename or f"review_image_{index}", "event_review", str(user_id))
            result = s3.upload_file_bytes(file_key, body, image_file.content_type or "image/jpeg")
            uploaded_items.append({"key": result["file_key"], "url": result["url"], "sort": index})
        return uploaded_items
    except Exception:
        for item in uploaded_items:
            try:
                s3.delete_file(item["key"])
            except Exception:
                logger.warning("리뷰 이미지 업로드 실패 후 정리 실패: key=%s", item["key"])
        raise


def _cleanup_uploaded_review_items(uploaded_items: list[dict[str, Any]]) -> None:
    if not uploaded_items:
        return
    s3 = S3FileUtil()
    for item in uploaded_items:
        try:
            s3.delete_file(item["key"])
        except Exception:
            logger.warning("리뷰 이미지 업로드 롤백 실패: key=%s", item["key"])


def _review_images_for_response(raw_images: object) -> list[str] | None:
    if not isinstance(raw_images, list):
        return None
    values: list[str] = []
    for item in raw_images:
        if isinstance(item, str) and item.strip():
            values.append(_review_image_url_for_response(item))
        elif isinstance(item, dict):
            raw = item.get("key") or item.get("url")
            if isinstance(raw, str) and raw.strip():
                values.append(_review_image_url_for_response(raw))
    return values[:MAX_REVIEW_IMAGE_COUNT]


def _review_images_for_storage(raw_images: object) -> list[dict[str, Any]] | None:
    if raw_images in (None, "", [], {}):
        return None
    if not isinstance(raw_images, list):
        raise HTTPException(status_code=422, detail={"code": "INVALID_REVIEW_IMAGES", "content": "review_images는 문자열 배열이어야 합니다."})
    stored: list[dict[str, Any]] = []
    for index, item in enumerate(raw_images[:MAX_REVIEW_IMAGE_COUNT]):
        if isinstance(item, str) and item.strip():
            stored.append({"url": item.strip(), "sort": index})
        elif isinstance(item, dict):
            raw = item.get("url") or item.get("key")
            if isinstance(raw, str) and raw.strip():
                stored.append({"url": raw.strip(), "sort": index})
    return stored or None


def _review_image_urls_for_space_condition_review(raw_images: object) -> list[str]:
    """Create presigned APIND input URLs from event-review image storage values."""
    if not isinstance(raw_images, list):
        return []

    urls: list[str] = []
    for item in raw_images:
        if isinstance(item, str):
            raw = item
        elif isinstance(item, dict):
            raw = item.get("key") or item.get("url")
        else:
            raw = None
        if isinstance(raw, str) and raw.strip():
            urls.append(_build_space_condition_review_url(raw.strip()))
    return urls[:MAX_REVIEW_IMAGE_COUNT]


async def _analyze_proposer_review_space_condition(*, event: Event, review: EventReview) -> None:
    """Persist a non-blocking AI result for the event proposer's review images."""
    if event.proposer_id is None or int(review.user_id) != int(event.proposer_id):
        return

    image_urls = _review_image_urls_for_space_condition_review(review.review_images)
    if len(image_urls) < MIN_PROPOSER_CONDITION_REVIEW_IMAGE_COUNT:
        review.space_condition_review = {"status": "NOT_REQUESTED"}
        return

    review.space_condition_review = await analyze_space_condition_images(image_urls)


def _space_condition_review_response(raw_condition_review: object) -> EventRuntimeCheckoutConditionReview:
    try:
        result = EventRuntimeCheckoutConditionReview.model_validate(
            normalize_persisted_space_condition_review(raw_condition_review)
        )
        for finding in result.image_findings:
            if finding.image_url:
                finding.image_url = _review_image_url_for_response(finding.image_url)
        return result
    except (TypeError, ValueError, ValidationError):
        return EventRuntimeCheckoutConditionReview(
            status="FAILED",
            error_code="SPACE_CONDITION_REVIEW_PERSISTED_DATA_INVALID",
            error_message={
                "ko": "AI 이미지 검토 결과를 확인할 수 없습니다. 공간 제공자가 직접 검토할 수 있습니다.",
                "en": "The AI image review result is unavailable. The space provider can review it manually.",
            },
        )


async def _parse_event_review_request(
    http_request: Request,
    model_type: type[EventReviewCreateRequest] | type[EventReviewUpdateRequest],
) -> tuple[EventReviewCreateRequest | EventReviewUpdateRequest, list[UploadFile]]:
    content_type = (http_request.headers.get("content-type") or "").lower()
    try:
        if content_type.startswith("multipart/form-data"):
            form = await http_request.form()
            data_raw = form.get("data") or form.get("review") or "{}"
            data = json.loads(str(data_raw)) if isinstance(data_raw, str) else {}
            image_files = []
            for field_name in ("review_image_files", "review_images", "image_files"):
                for file in form.getlist(field_name):
                    if getattr(file, "filename", None):
                        image_files.append(file)
            if len(image_files) > MAX_REVIEW_IMAGE_COUNT:
                raise HTTPException(status_code=400, detail=f"리뷰 사진은 최대 {MAX_REVIEW_IMAGE_COUNT}장까지 업로드할 수 있습니다.")
            return model_type.model_validate(data), image_files

        body = await http_request.json()
        return model_type.model_validate(body), []
    except json.JSONDecodeError:
        raise HTTPException(status_code=422, detail={"code": "INVALID_REVIEW_DATA", "content": "리뷰 data JSON 형식이 올바르지 않습니다."})
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors())


def _attendance_metadata(attendance: EventAttendanceLog) -> dict[str, Any]:
    return dict(attendance.metadata_json or {}) if isinstance(attendance.metadata_json, dict) else {}


def _checkout_response_from_attendance(attendance: EventAttendanceLog, *, event_id: int) -> EventRuntimeCheckoutResponse:
    metadata = _attendance_metadata(attendance)
    checkout = metadata.get("checkout") if isinstance(metadata.get("checkout"), dict) else {}
    similarity = checkout.get("similarity") if isinstance(checkout.get("similarity"), dict) else {}
    checklist = checkout.get("checklist") if isinstance(checkout.get("checklist"), dict) else {}
    checklist_payload = {
        "cleanup_completed": bool(checklist.get("cleanup_completed", False)),
        "energy_safety_completed": bool(checklist.get("energy_safety_completed", False)),
        "fixtures_facilities_ok": bool(checklist.get("fixtures_facilities_ok", False)),
        "security_closed": bool(checklist.get("security_closed", False)),
        "community_issue_free": bool(checklist.get("community_issue_free", False)),
    }
    images = checkout.get("images") if isinstance(checkout.get("images"), list) else []
    raw_condition_review = checkout.get("condition_review") if isinstance(checkout.get("condition_review"), dict) else {}
    condition_review = _space_condition_review_response(raw_condition_review)
    return EventRuntimeCheckoutResponse(
        event_id=event_id,
        attendance_log_id=attendance.id,
        status="CHECKED_OUT" if attendance.checked_out_at else "CHECKED_IN",
        checked_in_at=attendance.checked_in_at,
        checked_out_at=attendance.checked_out_at,
        checklist=checklist_payload,
        memo=checkout.get("memo"),
        reference_image_url=(_review_image_url_for_response(similarity["reference_image_url"]) if similarity.get("reference_image_url") else None),
        checkout_images=[
            EventRuntimeCheckoutImageAsset(
                key=str(item.get("key")),
                url=_build_public_file_url(str(item.get("key"))),
                sort=int(item.get("sort", index)),
            )
            for index, item in enumerate(images)
            if isinstance(item, dict) and item.get("key") and item.get("url")
        ],
        similarity_check_status=str(similarity.get("status") or "SKIPPED"),
        average_similarity=similarity.get("average_similarity"),
        similarities=[float(value) for value in (similarity.get("similarities") or [])],
        evidence_requested=bool(similarity.get("evidence_requested", False)),
        condition_review=condition_review,
    )


def _completion_review_decision_options(locale: str | None = None) -> list[EventCompletionReviewDecisionOption]:
    localized_options = {
        "APPROVED": (
            "승인",
            "공간 제공자가 공간이 원상 복구됐고 사용이 완료됐음을 확인합니다.",
            "Approved",
            "The provider confirms that the space has been restored and use is complete.",
        ),
        "REJECTED": (
            "반려",
            "제출된 증빙을 기준으로 공간 사용 완료를 승인하지 않습니다.",
            "Rejected",
            "The provider does not approve completion based on the submitted evidence.",
        ),
        "FACT_MATCHED": (
            "사실과 일치함",
            "제출 기록으로 공간 마무리가 정상 완료됐음을 확인했습니다.",
            "Matches the facts",
            "The submitted records confirm that space cleanup was completed properly.",
        ),
        "SUPPLEMENT_REQUIRED": (
            "일부 보완이 필요함",
            "일부 항목에 대해 추가 설명 또는 보완이 필요합니다.",
            "Some supplementation required",
            "Additional explanation or supplementation is required for some items.",
        ),
        "ADDITIONAL_REVIEW_REQUIRED": (
            "추가 확인 필요함",
            "제출 기록만으로 판단하기 어려워 추가 확인이 필요합니다.",
            "Additional review required",
            "The submitted records are not enough to decide, so additional review is required.",
        ),
    }
    response_locale = _response_locale(locale)
    return [
        EventCompletionReviewDecisionOption(
            key=key,
            label=values[2] if response_locale == "en" else values[0],
            description=values[3] if response_locale == "en" else values[1],
        )
        for key, values in localized_options.items()
    ]


def _completion_review_record_from_metadata(metadata: dict[str, Any]) -> EventCompletionReviewRecord | None:
    review = metadata.get("completion_review") if isinstance(metadata.get("completion_review"), dict) else None
    if not review:
        return None
    decision = review.get("decision")
    reviewed_by_user_id = review.get("reviewed_by_user_id")
    reviewed_at_raw = review.get("reviewed_at")
    if decision not in {"APPROVED", "REJECTED", "FACT_MATCHED", "SUPPLEMENT_REQUIRED", "ADDITIONAL_REVIEW_REQUIRED"} or reviewed_by_user_id is None or reviewed_at_raw is None:
        return None
    try:
        reviewed_at = reviewed_at_raw if isinstance(reviewed_at_raw, datetime) else datetime.fromisoformat(str(reviewed_at_raw))
    except ValueError:
        return None
    return EventCompletionReviewRecord(
        decision=decision,
        comment=review.get("comment"),
        reviewed_by_user_id=int(reviewed_by_user_id),
        reviewed_at=reviewed_at,
    )


def _completion_checkout_response_from_attendance(attendance: EventAttendanceLog, *, event_id: int) -> EventCompletionReviewCheckoutResponse:
    base = _checkout_response_from_attendance(attendance, event_id=event_id).model_dump()
    metadata = _attendance_metadata(attendance)
    checkout = metadata.get("checkout") if isinstance(metadata.get("checkout"), dict) else {}
    submitted_by_user_id = checkout.get("submitted_by_user_id")
    return EventCompletionReviewCheckoutResponse(
        **base,
        submitted_by_user_id=int(submitted_by_user_id) if submitted_by_user_id is not None else None,
        submitted_by_role=checkout.get("submitted_by_role"),
    )


SPACE_SUITABILITY_VALUE_MAP = {
    "good_fit": "good_fit",
    "average": "average",
    "disappointing": "disappointing",
    "잘 맞아요": "good_fit",
    "만족해요": "good_fit",
    "보통이에요": "average",
    "적당해요": "average",
    "아쉬워요": "disappointing",
    "아쉬웠어요": "disappointing",
}

OPERATION_ADJUSTMENT_VALUE_MAP = {
    "none": "none",
    "needed": "needed",
    "strongly_needed": "strongly_needed",
    "아니요": "none",
    "없음": "none",
    "전혀 없음": "none",
    "전혀없음": "none",
    "필요 없음": "none",
    "필요없음": "none",
    "잘 맞아요": "none",
    "적당해요": "needed",
    "보통이에요": "needed",
    "필요해요": "needed",
    "필요했음": "needed",
    "필요함": "needed",
    "필요": "needed",
    "매우 필요해요": "strongly_needed",
    "매우 필요했음": "strongly_needed",
    "매우필요했음": "strongly_needed",
    "매우 필요함": "strongly_needed",
    "매우필요함": "strongly_needed",
    "많이 필요해요": "strongly_needed",
}


def _normalize_space_suitability(value: str) -> str:
    return SPACE_SUITABILITY_VALUE_MAP.get((value or "").strip(), (value or "").strip())


def _normalize_operation_adjustment_feedback(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = OPERATION_ADJUSTMENT_VALUE_MAP.get(value.strip(), value.strip())
    return normalized or None


def _event_review_edit_deadline(event: Event, review: EventReview) -> datetime | None:
    window = _event_utc_window(event)
    base_dt = window[1] if window is not None else review.created_at
    if base_dt is None:
        return None
    return base_dt + timedelta(days=REVIEW_EDIT_WINDOW_DAYS)


def _can_edit_event_review(event: Event, review: EventReview, *, now_dt: datetime | None = None) -> tuple[bool, datetime | None]:
    deadline = _event_review_edit_deadline(event, review)
    if deadline is None:
        return False, None
    now = now_dt or _now_utc_naive()
    return now <= deadline, deadline


def _event_review_response(review: EventReview, *, event: Event | None = None) -> EventReviewResponse:
    can_edit = False
    edit_deadline = None
    if event is not None:
        can_edit, edit_deadline = _can_edit_event_review(event, review)
    return EventReviewResponse(
        id=review.id,
        event_id=review.event_id,
        user_id=review.user_id,
        overall_experience_rating=review.overall_experience_rating,
        space_suitability=review.space_suitability,
        atmosphere_keywords=review.atmosphere_keywords,
        one_line_comment=review.one_line_comment,
        space_rating=review.space_rating,
        content_rating=review.content_rating,
        operation_rating=review.operation_rating,
        food_rating=review.food_rating,
        additional_comments=review.additional_comments,
        operation_adjustment_feedback=review.operation_adjustment_feedback,
        final_open_comments=review.final_open_comments,
        review_images=_review_images_for_response(review.review_images),
        space_condition_review=(
            _space_condition_review_response(review.space_condition_review).model_dump(mode="json")
            if review.space_condition_review is not None
            else None
        ),
        apind_rule_change_contexts=review.apind_rule_change_contexts,
        apind_rule_change_analysis_status=review.apind_rule_change_analysis_status,
        apind_rule_change_analyzed_at=(
            review.apind_rule_change_analyzed_at.isoformat() if review.apind_rule_change_analyzed_at else None
        ),
        created_at=review.created_at.isoformat() if review.created_at else None,
        updated_at=review.updated_at.isoformat() if review.updated_at else None,
        can_edit=can_edit,
        edit_deadline_at=edit_deadline.isoformat() if edit_deadline else None,
    )


def _event_payload_from_request(request: EventProposalRequest | EventProposalPatchRequest, event: Event | None = None) -> dict:
    activity_start_at = request.activity_start_at if request.activity_start_at is not None else getattr(event, "activity_start_at", None)
    activity_end_at = request.activity_end_at if request.activity_end_at is not None else getattr(event, "activity_end_at", None)
    return {
        "activity_date": request.activity_date if request.activity_date is not None else getattr(event, "activity_date", None),
        "activity_end_date": request.activity_end_date if request.activity_end_date is not None else getattr(event, "activity_end_date", None),
        "activity_start_at": activity_start_at.isoformat() if hasattr(activity_start_at, "isoformat") else activity_start_at,
        "activity_end_at": activity_end_at.isoformat() if hasattr(activity_end_at, "isoformat") else activity_end_at,
        "categories": request.categories if request.categories is not None else getattr(event, "categories", []) or [],
        "equipment_types": request.equipment_types if request.equipment_types is not None else getattr(event, "equipment_types", []) or [],
        "expected_participants": request.expected_participants if request.expected_participants is not None else getattr(event, "expected_participants", 0),
        "purpose": request.purpose if request.purpose is not None else getattr(event, "purpose", "") or "",
        "participation_mode": request.participation_mode if request.participation_mode is not None else getattr(event, "participation_mode", None),
        "noise_level": request.noise_level if request.noise_level is not None else getattr(event, "noise_level", None),
        "food_policy": request.food_policy if request.food_policy is not None else getattr(event, "food_policy", None),
        "alcohol_policy": request.alcohol_policy if request.alcohol_policy is not None else getattr(event, "alcohol_policy", None),
        "special_requests": request.special_requests if request.special_requests is not None else getattr(event, "special_requests", "") or "",
        "start_time": request.start_time if request.start_time is not None else getattr(event, "start_time", None),
        "end_time": request.end_time if request.end_time is not None else getattr(event, "end_time", None),
        "time_slots": request.time_slots if request.time_slots is not None else getattr(event, "time_slots", []) or [],
        "title": request.title if request.title is not None else getattr(event, "title", None),
    }


def _apply_patch_to_event(event: Event, request: EventProposalPatchRequest, *, locale: str | None = None) -> None:
    for field in (
        "activity_date",
        "activity_end_date",
        "time_slots",
        "start_time",
        "end_time",
        "title",
        "expected_participants",
        "purpose",
        "categories",
        "participation_mode",
        "equipment_types",
        "noise_level",
        "food_policy",
        "alcohol_policy",
        "special_requests",
    ):
        value = getattr(request, field)
        if value is not None or (field == "activity_end_date" and field in request.model_fields_set):
            setattr(event, field, value)
    schedule_changed = any(getattr(request, field) is not None for field in ("activity_date", "start_time", "end_time"))
    schedule_changed = schedule_changed or "activity_end_date" in request.model_fields_set
    if (
        schedule_changed
        or request.activity_start_at is not None
        or request.activity_end_at is not None
        or event.activity_start_at is None
        or event.activity_end_at is None
    ):
        _apply_event_request_utc_window(event, request, locale=locale, keep_unspecified=not schedule_changed)


def _sync_deliberation_with_event_patch(deliberation: EventDeliberation | None, event: Event, space: Space) -> None:
    if deliberation is None or deliberation.status == "COMPLETED":
        return
    deliberation.space_id = event.space_id
    deliberation.risk_score = (event.risk_assess_result or {}).get("risk_score") if isinstance(event.risk_assess_result, dict) else None
    deliberation.risk_class = (event.risk_assess_result or {}).get("risk_class") if isinstance(event.risk_assess_result, dict) else None
    deliberation.event_summary_snapshot = _event_summary_snapshot_for_deliberation(event)
    deliberation.space_rule_summary = _space_rule_summary_for_deliberation(space)
    if (event.proposal_check_status or "").upper() == "LIGHT_DELIBERATION" and isinstance(deliberation.approval_context, dict):
        approval_context = dict(deliberation.approval_context)
        light_adjustment = approval_context.get("light_adjustment")
        if isinstance(light_adjustment, dict):
            light_adjustment = dict(light_adjustment)
            light_adjustment.pop("proposer_submission", None)
            light_adjustment.pop("owner_review", None)
            light_adjustment.pop("applied_policy", None)
            approval_context["light_adjustment"] = light_adjustment
            deliberation.approval_context = approval_context
            deliberation.status = "REQUESTED"


def _event_summary_snapshot_for_deliberation(event: Event) -> dict[str, Any]:
    if event.time_slots:
        schedule = ", ".join(event.time_slots)
    elif event.start_time and event.end_time:
        schedule = f"{event.start_time}~{event.end_time}"
    else:
        schedule = event.activity_date
    return {
        "activity": event.title,
        "schedule": schedule,
        "people": f"{event.expected_participants}명",
        "equipment": ", ".join(_to_display_text_list(event.equipment_types)) if event.equipment_types else "없음",
        "food_drink": ", ".join(item for item in [event.food_policy, event.alcohol_policy] if item) or "없음",
    }


def _space_rule_summary_for_deliberation(space: Space) -> list[dict[str, Any]]:
    admin_rules = _active_space_admin_rules(space)
    summary: list[dict[str, Any]] = []
    for key in (
        "operation_hours",
        "max_capacity",
        "entry_method",
        "approval_method",
        "restricted_equipment",
        "provided_equipment",
        "food_policy",
        "alcohol_policy",
        "allowed_decibel",
    ):
        value = admin_rules.get(key)
        if value not in (None, "", [], {}):
            summary.append({"title": key, "detail": value if isinstance(value, str) else str(value)})
    return summary[:5]


def _apply_policy_check(event: Event, space: Space, event_payload: dict) -> None:
    proposal_check_result = evaluate_event_policy_checks(operating_history.frozen_policy_space(event, space), event_payload)
    review_result = proposal_check_result.get("review_result", {})
    event.proposal_check_result = proposal_check_result
    event.proposal_check_status = review_result.get("status")
    event.mismatch_count = int(proposal_check_result.get("mismatch_count", 0))
    policy_event_status = review_result.get("event_status")
    score_risk_class = ""
    if isinstance(event.risk_assess_result, dict):
        score_risk_class = str(event.risk_assess_result.get("risk_class") or "")

    # 정책 체크 결과가 최종 라우팅의 기준이다.
    # Risk Class는 가격/표시 보조 정보로 사용하되, High만 안전상 일반 숙의로 상향한다.
    score_status_by_class = {
        "LOW": "risk_completed",
        "MEDIUM": "risk_completed",
        "HIGH": "need_deliberation",
    }.get(score_risk_class.upper())

    if policy_event_status and score_status_by_class:
        severity = {"risk_completed": 0, "light_deliberation_required": 1, "need_deliberation": 2}
        policy_level = severity.get(policy_event_status, 0)
        score_level = severity.get(score_status_by_class, 0)
        event.status = policy_event_status if policy_level >= score_level else score_status_by_class
    elif policy_event_status:
        event.status = policy_event_status
    elif score_status_by_class:
        event.status = score_status_by_class
    proposal_check_status = (event.proposal_check_status or "").upper()
    if proposal_check_status == "GENERAL_DELIBERATION":
        event.status = "need_deliberation"
    elif proposal_check_status == "LIGHT_DELIBERATION" and event.status != "need_deliberation":
        event.status = "light_deliberation_required"
    elif proposal_check_status == "AUTO_PASS" and event.status == "light_deliberation_required":
        event.status = "risk_completed"
    if isinstance(event.risk_assess_result, dict):
        risk_result = dict(event.risk_assess_result)
        risk_result["policy_check_status"] = event.proposal_check_status
        risk_result["policy_check_event_status"] = policy_event_status
        risk_result["policy_check_mismatch_count"] = event.mismatch_count
        if event.status == "light_deliberation_required":
            risk_result["decision"] = "LIGHT_DELIBERATION"
            risk_result["decision_message"] = "공간 규칙과 이벤트 조건이 일부 충돌하여 간단 조정이 필요합니다."
        elif event.status == "need_deliberation":
            risk_result["decision"] = "NEEDS_DELIBERATION"
            risk_result["decision_message"] = "공간 규칙과 이벤트 조건의 충돌이 커 함께 조정이 필요합니다."
        event.risk_assess_result = risk_result
    set_event_lifecycle_from_policy_status(event)
    if event.status == "risk_completed":
        operating_history.record_approved_conditions(event)


def _auto_approve_self_owned_light_deliberation_if_needed(event: Event, space: Space) -> bool:
    """Deprecated: 경량 숙의 자기승인 보정은 현재 화면 기획과 맞지 않아 사용하지 않는다."""
    return False
    if event.status != "light_deliberation_required":
        return False
    if (space.owner_id or "").strip() != f"u_{event.proposer_id}":
        return False

    risk_result = dict(event.risk_assess_result) if isinstance(event.risk_assess_result, dict) else {}
    risk_result["self_owned_light_deliberation_auto_approved"] = {
        "approved_at": datetime.utcnow().isoformat(),
        "reason": "space_owner_and_event_proposer_are_same_user",
    }
    event.risk_assess_result = risk_result
    event.status = "risk_completed"
    set_event_lifecycle_from_policy_status(event)
    return True


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_time(value: str | None) -> time | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        return None


def _event_time_state(event: Event, *, now_dt: datetime) -> str:
    window = _event_utc_window(event)
    if window is None:
        return "unknown"
    start_at, end_at = window
    if getattr(event, "early_ended_at", None) is not None:
        end_at = min(end_at, event.early_ended_at)
    if now_dt < start_at:
        return "enterable" if now_dt.date() == start_at.date() else "upcoming"
    if now_dt >= end_at:
        return "today_after_end" if now_dt.date() == end_at.date() else "ended"
    return "in_use"


def _event_runtime_time_state(event: Event, *, now_dt: datetime) -> str:
    """
    운영 화면용 시간 상태.

    운영/나의활동 화면에서는 예약 종료시각이 지나면 즉시 종료로 판정한다.
    """
    return _event_time_state(event, now_dt=now_dt)


def _extract_qr_token(raw_value: str) -> str:
    value = (raw_value or "").strip()
    if not value:
        return value
    decoded_value = unquote(value)
    if decoded_value != value and (decoded_value.startswith("{") or "qr_token=" in decoded_value or "token=" in decoded_value):
        return _extract_qr_token(decoded_value)
    if not value.startswith("{"):
        parsed = urlsplit(value)
        if parsed.scheme == "https" and value.partition("#")[0] in {qr_entry_link(), qr_entry_link(app_open=True), build_universal_link(QR_CHECKIN_APP_PATH), *brand.QR_LEGACY_ENTRY_URLS}:
            token_values = parse_qs(parsed.fragment).get("qr_token")
            return token_values[0].strip() if token_values and len(token_values) == 1 else ""
        # Accept FE's Android custom scheme and the original relative API QR,
        # never extract credentials from arbitrary external URLs.
        is_app_link = (
            parsed.scheme == config.APP_DEEP_LINK_SCHEME and parsed.netloc == "entry"
            and parsed.path == "/check-in" and not parsed.fragment
        )
        is_legacy_endpoint = (
            not parsed.scheme and not parsed.netloc
            and parsed.path == "/api/events/runtime/qr-checkin" and not parsed.fragment
        )
        if is_app_link or is_legacy_endpoint:
            query = parse_qs(parsed.query)
            token_values = query.get("qr_token") or query.get("token")
            return token_values[0].strip() if token_values and len(token_values) == 1 else ""
        if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
            return ""
        return value
    try:
        payload = json.loads(value)
    except Exception:
        return value
    if not isinstance(payload, dict):
        return value
    token = payload.get("qr_token") or payload.get("token")
    if token is None and payload.get("scan_endpoint") is not None:
        return _extract_qr_token(str(payload.get("scan_endpoint")))
    return str(token).strip() if token is not None else value


def _qr_token_from_checkin_request(request: EventQrCheckInRequest | None, query_qr_token: str | None) -> str:
    candidates = [
        query_qr_token,
        request.qr_token if request else None,
        request.qr_content if request else None,
        request.token if request else None,
    ]
    for candidate in candidates:
        value = _extract_qr_token(str(candidate)) if candidate is not None else ""
        if value:
            return value
    return ""


def _checkin_request_context(request: EventQrCheckInRequest | None) -> tuple[str, int | None]:
    """Return client-provided navigation context without ever logging the QR token."""
    if request is None:
        return "unspecified", None
    return request.checkin_source or "unspecified", request.notification_id


def _log_event_checkin_failure(
    *,
    user_id: int,
    event_id: int | None,
    checkin_source: str,
    notification_id: int | None,
    qr_token_present: bool,
    exc: HTTPException,
) -> None:
    code, _ = _extract_http_exception_code_content(exc)
    logger.warning(
        "[EVENT_CHECKIN_ERROR] user_id=%s event_id=%s checkin_source=%s notification_id=%s qr_token_present=%s status=%s code=%s",
        user_id,
        event_id,
        checkin_source,
        notification_id,
        qr_token_present,
        exc.status_code,
        code,
    )


def _assert_event_joinable(event: Event) -> None:
    lifecycle_status = event.lifecycle_status or ""
    if lifecycle_status in EVENT_JOIN_BLOCKED_LIFECYCLE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "EVENT_NOT_JOINABLE",
                "content": "종료되었거나 신청할 수 없는 이벤트입니다.",
                "lifecycle_status": lifecycle_status,
            },
        )

    time_state = _event_time_state(event, now_dt=_now_utc_naive())
    if time_state in {"ended", "today_after_end"}:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "EVENT_ALREADY_ENDED",
                "content": "이미 종료된 이벤트에는 참여를 신청할 수 없습니다.",
                "time_state": time_state,
            },
        )


def _operating_sort_key(event: Event, *, now_dt: datetime) -> tuple:
    # 운영 이벤트: 이용중 -> 승인대기 -> 이용예정 -> 기타
    state = _event_runtime_time_state(event, now_dt=now_dt)
    pending_statuses = {"risk_pending", "light_deliberation_required", "need_deliberation", "deliberation_requested"}
    if state == "in_use":
        bucket = 0  # 이용중
    elif event.status in pending_statuses:
        bucket = 1  # 승인대기(숙의/리스크 대기 포함)
    elif state in {"upcoming", "enterable"}:
        bucket = 2  # 이용예정
    else:
        bucket = 3  # 기타(종료 등)

    status_rank = {
        "risk_completed": 0,
        "deliberation_requested": 1,
        "light_deliberation_required": 2,
        "need_deliberation": 3,
        "risk_pending": 4,
    }.get(event.status, 9)
    registered_at = event.created_at or datetime.min
    sort_seconds = int((registered_at - datetime(1970, 1, 1)).total_seconds()) if registered_at != datetime.min else 0
    # 상태 우선순위는 유지하되, 같은 상태에서는 최근 생성한 모임이 먼저 보인다.
    return (bucket, status_rank, -sort_seconds, -(event.id or 0))


def _participating_sort_key(event: Event, *, now_dt: datetime, registered_at: datetime | None = None) -> tuple:
    # 참여 이벤트: 입장가능 -> 입장한(진행중) -> 이용예정 -> 기타
    state = _event_runtime_time_state(event, now_dt=now_dt)
    if state == "enterable":
        bucket = 0
    elif state == "in_use":
        bucket = 1
    elif state == "upcoming":
        bucket = 2
    else:
        bucket = 3
    joined_at = registered_at or event.created_at or datetime.min
    sort_seconds = int((joined_at - datetime(1970, 1, 1)).total_seconds()) if joined_at != datetime.min else 0
    # 참여 모임은 참여 신청 시각을 최근 등록 기준으로 사용한다.
    return (bucket, -sort_seconds, -(event.id or 0))


def _parse_slot_duration_seconds(slot: str) -> int:
    try:
        start_raw, end_raw = [value.strip() for value in slot.split("~", 1)]
        start_dt = datetime.strptime(start_raw, "%H:%M")
        end_dt = datetime.strptime(end_raw, "%H:%M")
        if end_dt <= start_dt:
            end_dt += timedelta(days=1)
        return int((end_dt - start_dt).total_seconds())
    except Exception:
        return 0


def _reserved_seconds(event: Event) -> int:
    if event.time_slots:
        total = sum(_parse_slot_duration_seconds(slot) for slot in event.time_slots if isinstance(slot, str))
        if total > 0:
            return total
    start_time = _parse_time(event.start_time)
    end_time = _parse_time(event.end_time)
    if start_time and end_time:
        base_date = _now_utc_naive().date()
        start_dt = datetime.combine(base_date, start_time)
        end_dt = datetime.combine(base_date, end_time)
        if end_dt <= start_dt:
            end_dt += timedelta(days=1)
        return int((end_dt - start_dt).total_seconds())
    return 0


def _runtime_rule_summary(space: Space, locale: str | None = None) -> EventRuntimeStatusRuleSummary:
    admin_rules = _active_space_admin_rules(space)

    restricted_devices = (
        admin_rules.get("restricted_equipment")
        or admin_rules.get("restricted_devices")
        or admin_rules.get("restricted_device_types")
        or admin_rules.get("usage_restricted_devices")
        or []
    )
    provided_equipment = admin_rules.get("provided_equipment") or admin_rules.get("equipment") or []
    cleanup_items = admin_rules.get("cleanup_items") or admin_rules.get("cleanup_rules") or admin_rules.get("post_use_cleanup")
    food = admin_rules.get("food_policy") or admin_rules.get("food_rules")
    noise = admin_rules.get("noise_policy") or admin_rules.get("noise_rules")
    if not noise:
        allowed_decibel = admin_rules.get("allowed_decibel")
        quiet_hours = admin_rules.get("quiet_hours")
        noise_parts: list[str] = []
        if allowed_decibel not in (None, "", [], {}):
            noise_parts.append(f"허용 데시벨 범위: {allowed_decibel}dB")
        if quiet_hours not in (None, "", [], {}):
            noise_parts.append(f"정숙 시간: {_event_display_joined(quiet_hours, locale)}")
        noise = "\n".join(noise_parts) if noise_parts else None

    return EventRuntimeStatusRuleSummary(
        food=_event_display_joined(food, locale),
        noise=_event_display_text(str(noise), locale) if noise else None,
        restricted_devices=[str(_event_display_text(item, locale)) for item in _to_display_text_list(restricted_devices)],
        cleanup_items=_event_display_joined(cleanup_items, locale),
        provided_equipment=[str(_event_display_text(item, locale)) for item in _to_display_text_list(provided_equipment)],
    )


async def _assert_event_runtime_member(session: AsyncSession, *, event_id: int, user_id: int) -> Event:
    stmt_event = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(selectinload(Event.space).selectinload(Space.space_rule_sets))
    )
    event_result = await session.execute(stmt_event)
    event = event_result.scalar_one_or_none()
    if not event or not event.space:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})

    if event.proposer_id == user_id:
        return event

    participant_stmt = select(EventParticipant).where(
        EventParticipant.event_id == event_id,
        EventParticipant.user_id == user_id,
        EventParticipant.deleted_at.is_(None),
        EventParticipant.application_status != "CANCELLED",
    )
    participant_result = await session.execute(participant_stmt)
    if participant_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=403, detail={"code": "EVENT_FORBIDDEN", "content": "이벤트 참여자/제안자만 접근할 수 있습니다."})
    return event


def _issue_status_label_and_theme(status: str, locale: str | None = None) -> tuple[str, str]:
    mapping = {
        "NEW": (_pick_locale_text(locale, "접수", "Received"), "blue"),
        "IN_PROGRESS": (_pick_locale_text(locale, "조치중", "In progress"), "orange"),
        "RESOLVED": (_pick_locale_text(locale, "완료", "Completed"), "green"),
        "UNRESOLVABLE": (_pick_locale_text(locale, "조치 불가", "Unable to resolve"), "red"),
    }
    return mapping.get(status, (_pick_locale_text(locale, "확인중", "Pending"), "gray"))


def _issue_status_dot_color(status: str) -> str:
    return {
        "NEW": "red",
        "IN_PROGRESS": "yellow",
        "RESOLVED": "green",
        "UNRESOLVABLE": "red",
    }.get(status, "gray")


def _issue_category_label(category: str, locale: str | None = None) -> str:
    normalized_category = normalize_event_issue_category(category)
    return {
        "NOISE": _pick_locale_text(locale, "소음", "Noise"),
        "TEMPERATURE": _pick_locale_text(locale, "온도", "Temperature"),
        "WIFI": _pick_locale_text(locale, "와이파이", "Wi-Fi"),
        "SEAT": _pick_locale_text(locale, "좌석", "Seating"),
        "FOOD": _pick_locale_text(locale, "식음료", "Food & drinks"),
        "ETC": _pick_locale_text(locale, "기타", "Other"),
    }.get(normalized_category, category)


def _issue_effective_category_code(issue: EventLiveIssue) -> str:
    return normalize_event_issue_category(issue.category, title=issue.title, description=issue.description)


def _issue_display_title(issue: EventLiveIssue) -> str:
    raw_title = str(issue.title or "").strip()
    if raw_title and raw_title.lower().replace(" ", "") not in {"theissue", "issue", "feedback", "이슈", "문제", "기타"}:
        return raw_title
    raw_description = str(issue.description or "").strip()
    if raw_description and raw_description.lower().replace(" ", "") not in {"theissue", "issue", "feedback", "이슈", "문제", "기타"}:
        return raw_description[:40]
    return f"{_issue_category_label(_issue_effective_category_code(issue))} 피드백"


def _issue_notification_payload(issue: EventLiveIssue) -> dict[str, Any]:
    category_code = _issue_effective_category_code(issue)
    return {
        "event_id": issue.event_id,
        "issue_id": issue.id,
        "status": issue.status,
        "issue_title": _issue_display_title(issue),
        "issue_description": issue.description,
        "issue_category_code": category_code,
        "issue_category_label": _issue_category_label(category_code),
    }


async def _assert_event_runtime_operator(session: AsyncSession, *, event_id: int, user_id: int) -> Event:
    stmt_event = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(selectinload(Event.space))
    )
    event_result = await session.execute(stmt_event)
    event = event_result.scalar_one_or_none()
    if not event or not event.space:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
    is_owner = event.space.owner_id == f"u_{user_id}"
    is_proposer = event.proposer_id == user_id
    if not (is_owner or is_proposer):
        raise HTTPException(status_code=403, detail={"code": "EVENT_FORBIDDEN", "content": "이벤트 제안자/공간등록자만 접근할 수 있습니다."})
    return event


def _issue_progress_steps(status: str, locale: str | None = None) -> list[EventIssueProgressStep]:
    steps = [
        EventIssueProgressStep(key="RECEIVED", label=_pick_locale_text(locale, "접수", "Received"), done=True, highlighted=status in {"NEW", "IN_PROGRESS", "RESOLVED", "UNRESOLVABLE"}),
        EventIssueProgressStep(key="IN_PROGRESS", label=_pick_locale_text(locale, "조치중", "In progress"), done=status in {"IN_PROGRESS", "RESOLVED", "UNRESOLVABLE"}, highlighted=status == "IN_PROGRESS"),
        EventIssueProgressStep(
            key="DONE",
            label=_pick_locale_text(locale, "완료", "Completed") if status != "UNRESOLVABLE" else _pick_locale_text(locale, "조치 불가", "Unable to resolve"),
            done=status in {"RESOLVED", "UNRESOLVABLE"},
            highlighted=status in {"RESOLVED", "UNRESOLVABLE"},
        ),
    ]
    return steps


def _parse_issue_metadata_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _build_event_fallout_guide(
    *,
    event: Event,
    payment: EventPayment | None,
    now_utc: datetime,
    locale: str | None = None,
) -> EventFalloutGuideResponse:
    response_locale = normalize_locale(locale)
    lifecycle_status = event.lifecycle_status or "PROPOSED"
    policy_status = _event_response_policy_status(event)
    next_actions: list[EventFalloutNextAction] = []
    fallout_reason: str | None = None
    recovery_target_status: str | None = None

    if lifecycle_status == "FAILED":
        fallout_reason = "이벤트 흐름 중 오류가 발생해 복구 경로 안내가 필요합니다."
        recovery_target_status = "PAYMENT_IN_PROGRESS"
        next_actions = [
            EventFalloutNextAction(
                key="retry_payment",
                label="결제 재시도",
                description="결제 단계에서 실패한 경우 결제를 다시 시도합니다.",
                suggested_endpoint=f"/api/payments/events/{event.id}",
                suggested_method="GET",
            ),
            EventFalloutNextAction(
                key="cancel_event",
                label="이벤트 취소",
                description="진행이 어려운 경우 이벤트를 취소 처리합니다.",
                suggested_endpoint=f"/api/events/{event.id}",
                suggested_method="PATCH",
            ),
        ]
    elif lifecycle_status == "EXPIRED_UNPAID":
        fallout_reason = "운영 종료 시각까지 결제가 완료되지 않아 이벤트가 만료되었습니다."
        recovery_target_status = None
        next_actions = [
            EventFalloutNextAction(
                key="create_new_event",
                label="새 이벤트 제안",
                description="이용 시간이 경과한 이벤트는 새롭게 제안해야 합니다.",
                suggested_endpoint="/api/events",
                suggested_method="POST",
            ),
        ]
    elif payment is not None and payment.status == "FAILED":
        fallout_reason = "결제 승인에 실패했습니다."
        recovery_target_status = "PAYMENT_COMPLETED"
        next_actions = [
            EventFalloutNextAction(
                key="retry_payment_confirm",
                label="결제 승인 재시도",
                description="PG 결제 키를 다시 받아 결제 승인 API를 재호출합니다.",
                suggested_endpoint=f"/api/payments/{payment.id}/confirm",
                suggested_method="POST",
            ),
            EventFalloutNextAction(
                key="payment_cancel",
                label="결제 취소",
                description="결제를 취소하고 이벤트 상태를 정리합니다.",
                suggested_endpoint=f"/api/payments/{payment.id}/cancel",
                suggested_method="POST",
            ),
        ]
    elif lifecycle_status == "REJECTED":
        fallout_reason = "공간 제공자가 공간 사용을 거절했습니다."
        recovery_target_status = None
        next_actions = [
            EventFalloutNextAction(
                key="create_new_event",
                label="새 이벤트 제안",
                description="다른 공간 또는 다른 일정으로 새 이벤트를 제안할 수 있습니다.",
                suggested_endpoint="/api/events",
                suggested_method="POST",
            ),
        ]
    elif lifecycle_status == "CANCELLED":
        fallout_reason = "현재 이벤트는 취소 상태입니다."
        recovery_target_status = None
        next_actions = [
            EventFalloutNextAction(
                key="create_new_event",
                label="새 이벤트 제안",
                description="동일 공간으로 새 이벤트를 다시 제안할 수 있습니다.",
                suggested_endpoint="/api/events",
                suggested_method="POST",
            ),
        ]
    elif event.deliberation is not None and event.deliberation.deadline_at is not None and event.deliberation.deadline_at < now_utc:
        fallout_reason = "숙의 마감 시간이 경과했습니다."
        recovery_target_status = "LIGHT_DELIBERATION_REQUIRED" if policy_status == "light_deliberation_required" else "GENERAL_DELIBERATION_REQUIRED"
        next_actions = [
            EventFalloutNextAction(
                key="submit_light_adjustment",
                label="조정안 제출",
                description="마감 경과 시 조정안을 제출해 숙의를 재개합니다.",
                suggested_endpoint=f"/api/deliberations/events/{event.id}/light-adjustment",
                suggested_method="POST",
            ),
            EventFalloutNextAction(
                key="request_peer_group_again",
                label="피어그룹 재요청",
                description="일반 숙의인 경우 피어그룹을 다시 선택해 요청합니다.",
                suggested_endpoint="/api/deliberations",
                suggested_method="POST",
            ),
        ]

    is_fallout = bool(fallout_reason)
    if not is_fallout:
        next_actions = [
            EventFalloutNextAction(
                key="continue_flow",
                label="현재 단계 계속 진행",
                description="현재 상태는 정상 플로우입니다.",
                suggested_endpoint=f"/api/events/{event.id}",
                suggested_method="GET",
            )
        ]

    if response_locale == "en":
        fallout_reason = str(_event_display_text(fallout_reason, response_locale)) if fallout_reason else None
        next_actions = [
            EventFalloutNextAction(
                **{
                    **action.model_dump(),
                    "label": str(_event_display_text(action.label, response_locale)),
                    "description": str(_event_display_text(action.description, response_locale)),
                }
            )
            for action in next_actions
        ]

    return EventFalloutGuideResponse(
        event_id=event.id,
        event_title=event.title,
        lifecycle_status=lifecycle_status,  # type: ignore[arg-type]
        policy_status=policy_status,  # type: ignore[arg-type]
        is_fallout=is_fallout,
        fallout_reason=fallout_reason,
        recovery_target_status=recovery_target_status,  # type: ignore[arg-type]
        next_actions=next_actions,
        updated_at=event.updated_at,
    )


def _normalize_my_event_role_scope(value: str | None) -> Literal["operating", "participating"] | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    snake_text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    compact = snake_text.lower().replace("-", "_").replace(" ", "_")
    compact_flat = compact.replace("_", "")
    all_aliases = {
        "all",
        "all_event",
        "all_events",
        "allevent",
        "allevents",
        "total",
        "total_event",
        "total_events",
        "totalevent",
        "totalevents",
        "전체",
        "전체이벤트",
        "전체_이벤트",
    }
    operating_aliases = {
        "operating",
        "operation",
        "host",
        "hosted",
        "hosting",
        "host_event",
        "host_events",
        "hostevent",
        "hostevents",
        "hosted_event",
        "hosted_events",
        "hostedevent",
        "hostedevents",
        "created",
        "created_event",
        "created_events",
        "createdevent",
        "createdevents",
        "proposed",
        "proposer",
        "proposing",
        "proposed_event",
        "proposed_events",
        "proposedevent",
        "proposedevents",
        "made",
        "made_event",
        "made_events",
        "madeevent",
        "madeevents",
        "mine",
        "my_events",
        "my_event",
        "myevent",
        "myevents",
        "my_created_event",
        "my_created_events",
        "mycreatedevent",
        "mycreatedevents",
        "my_made_event",
        "my_made_events",
        "mymadeevent",
        "mymadeevents",
        "owned_event",
        "owned_events",
        "ownedevent",
        "ownedevents",
        "내가만든이벤트",
        "내가_만든_이벤트",
        "내가제안한이벤트",
        "내가_제안한_이벤트",
    }
    participating_aliases = {
        "participating",
        "participated",
        "participant",
        "joined",
        "joined_event",
        "joined_events",
        "joinedevent",
        "joinedevents",
        "participating_event",
        "participating_events",
        "participatingevent",
        "participatingevents",
        "participated_event",
        "participated_events",
        "participatedevent",
        "participatedevents",
        "applied",
        "applied_event",
        "applied_events",
        "appliedevent",
        "appliedevents",
        "participation",
        "참여이벤트",
        "참여_이벤트",
        "내가참여한이벤트",
        "내가_참여한_이벤트",
    }
    if compact in all_aliases or compact_flat in all_aliases:
        return None
    if compact in operating_aliases or compact_flat in operating_aliases:
        return "operating"
    if compact in participating_aliases or compact_flat in participating_aliases:
        return "participating"
    raise HTTPException(
        status_code=422,
        detail={
            "code": "INVALID_ROLE_SCOPE",
            "content": "role_scope은 all/operating/participating 또는 created/proposed/joined 별칭만 사용할 수 있습니다.",
        },
    )


@router.get(
    "/me",
    response_model=List[EventProposalResponse],
    description=(
        "내가 운영/참여한 이벤트 목록을 조회합니다.\n\n"
        "- `role_scope=all`: 운영+참여 모두 반환(운영 우선)\n"
        "- `role_scope=operating`: 내가 제안자이거나 내가 등록한 공간에 제안된 이벤트 반환\n"
        "- `role_scope=participating`: 내가 참여자인 이벤트만 반환\n"
        "- `role_scope` 미전달: 운영+참여 모두 반환(운영 우선)\n"
        "- FE 호환 파라미터: `roleScope`, `scope`도 동일하게 처리\n\n"
        "정렬 규칙:\n"
        "- 전체: 운영 이벤트 먼저, 그다음 참여 이벤트\n"
        "- 운영 내: 이용중 -> 승인대기 -> 이용예정 -> 기타\n"
        "- 참여 내: 입장가능 -> 입장한(진행중) -> 이용예정 -> 기타\n\n"
        "응답 필드:\n"
        "- `payment_id`: 현재 로그인 사용자 기준 결제 레코드 ID(없으면 null)\n\n"
        "- `next_step`: 진행중 이벤트 라우팅도 포함합니다. "
        "`EVENT_RUNTIME_HOST`는 운영자 체크인/라이브 대시보드, "
        "`EVENT_RUNTIME_PARTICIPANT`는 참여자 체크인/이용 현황 화면입니다.\n"
        "- `next_step_endpoint`: 진행중 운영자는 `/api/events/{event_id}/runtime/host-dashboard`, "
        "참여자는 `/api/events/{event_id}/runtime/status`로 내려갑니다.\n\n"
        "- `post_event_action`: `EVENT_COMPLETED` 카드의 우선 CTA. "
        "SUBMIT_EVIDENCE=증빙 제출, WRITE_REVIEW=리뷰 작성, VIEW_RECEIPT=영수증 보기, NONE=없음\n"
        "- `review_required`, `evidence_submission_required`: 완료 이후 FE 화면 이동/버튼 노출 판단용 boolean\n\n"
        "### `event.status` (정책 상태)\n"
        "| status | 의미 | 대표 케이스 |\n"
        "|---|---|---|\n"
        "| `risk_pending` | 리스크 계산/검토 대기 | 제안 직후 계산 전 |\n"
        "| `risk_completed` | 정책상 승인 가능 | 자동 승인 or 숙의 완료 후 승인 |\n"
        "| `light_deliberation_required` | 경량 숙의 필요 | 정책/리스크가 경량 조정 구간 |\n"
        "| `need_deliberation` | 일반 숙의 필요 | 정책/리스크가 일반 숙의 구간 |\n"
        "| `deliberation_requested` | 숙의 요청 생성됨 | 피어그룹 선택 후 숙의 생성 완료 |\n\n"
        "### `event.lifecycle_status` (운영 상태)\n"
        "| lifecycle_status | 의미 | 대표 케이스 |\n"
        "|---|---|---|\n"
        "| `PROPOSED` | 이벤트 생성 | 제안서 저장 직후 |\n"
        "| `UNDER_REVIEW` | 정책 검토 중 | 리스크 계산/판정 진행 |\n"
        "| `LIGHT_DELIBERATION_REQUIRED` | 경량 숙의 대기 | 경량 숙의 필요 판정, 제안자 조정안 제출 전 |\n"
        "| `GENERAL_DELIBERATION_REQUIRED` | 일반 숙의 대기 | 일반 숙의 필요 판정 |\n"
        "| `DELIBERATION_IN_PROGRESS` | 숙의 진행 중 | 경량 조정안 제출 후 공간 등록자 검토 대기 또는 일반 숙의 피어 의견 수집/검토 중 |\n"
        "| `APPROVED` | 승인 완료 | 숙의/정책 승인 완료 |\n"
        "| `PAYMENT_PENDING` | 결제 대기 | 결제 전 |\n"
        "| `PAYMENT_IN_PROGRESS` | 결제 진행 중 | 결제 화면 진입 후 진행 |\n"
        "| `PAYMENT_COMPLETED` | 결제 완료 | 결제 승인 성공 |\n"
        "| `EXPIRED_UNPAID` | 결제 미완료 만료 | 종료 시각까지 결제 미완료 |\n"
        "| `EVENT_IN_PROGRESS` | 이벤트 운영/이용 진행 | 시작 시간 도달(자동 전환) 또는 체크인 발생 |\n"
        "| `EVENT_COMPLETED` | 이벤트 운영 종료/완료 | 이후 CTA는 `post_event_action` 기준으로 분기 |\n"
        "| `CANCELLED` | 취소됨 | 운영자/시스템 취소 |\n"
        "| `FAILED` | 실패 | 결제/운영 실패 |\n\n"
        "### 운영 자동 전이(스케줄러)\n"
        "- `PAYMENT_PENDING|PAYMENT_IN_PROGRESS` + 종료시각 경과 => `EXPIRED_UNPAID`\n"
        "- `PAYMENT_COMPLETED` + 시작시각 도달 => `EVENT_IN_PROGRESS`\n"
        "- `PAYMENT_COMPLETED|EVENT_IN_PROGRESS` + 종료시각 경과 => `EVENT_COMPLETED`"
    ),
    openapi_extra={"summary": "내가 운영/참여한 이벤트 목록 조회", "x-summary-kr": "내가 운영/참여한 이벤트 목록 조회"},
)
async def list_my_events(
    request: Request,
    role_scope: str | None = Query(
        None,
        description=(
            "조회 범위. all=전체, operating=내가 제안한 이벤트, participating=참여중. "
            "FE 호환 별칭: created/createdEvent/proposed/proposedEvent/hosted/hostedEvent => operating, "
            "joined/joinedEvent/participated/participatedEvent => participating. "
            "미전달 시 내가 제안한 이벤트+참여 이벤트 전체"
        ),
        examples=["all", "operating", "participating", "createdEvent", "proposedEvent", "joinedEvent"],
    ),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    raw_role_scope = role_scope
    raw_role_scope_camel = request.query_params.get("roleScope")
    raw_scope = request.query_params.get("scope")
    role_scope_value = raw_role_scope
    if role_scope_value is None:
        role_scope_value = raw_role_scope_camel or raw_scope
    normalized_role_scope = _normalize_my_event_role_scope(role_scope_value)
    async for session in get_async_db():
        now_dt = _now_utc_naive()

        operating_events: list[Event] = []
        participating_events: list[Event] = []
        participating_registered_at_by_event_id: dict[int, datetime] = {}

        if normalized_role_scope in (None, "operating"):
            operating_stmt = (
                select(Event)
                .join(Space, Event.space_id == Space.id)
                .options(selectinload(Event.payments), selectinload(Event.deliberation))
                .where(
                    Event.proposer_id == user_id,
                    Event.deleted_at.is_(None),
                    Space.deleted_at.is_(None),
                )
            )
            operating_res = await session.execute(operating_stmt)
            operating_events = _dedupe_events_by_identity(list(operating_res.scalars().unique().all()))
            operating_events.sort(key=lambda event: _operating_sort_key(event, now_dt=now_dt))

        if normalized_role_scope in (None, "participating"):
            participating_stmt = (
                select(Event, EventParticipant)
                .options(selectinload(Event.payments), selectinload(Event.deliberation))
                .join(EventParticipant, Event.id == EventParticipant.event_id)
                .where(
                    EventParticipant.user_id == user_id,
                    EventParticipant.deleted_at.is_(None),
                    EventParticipant.application_status != "CANCELLED",
                    Event.deleted_at.is_(None),
                )
            )
            participating_res = await session.execute(participating_stmt)
            participating_rows = list(participating_res.unique().all())
            participating_events = _dedupe_events_by_identity([row[0] for row in participating_rows])
            for event, participant in participating_rows:
                if event.id is None:
                    continue
                joined_at = participant.created_at
                current = participating_registered_at_by_event_id.get(event.id)
                if current is None or (joined_at is not None and joined_at > current):
                    participating_registered_at_by_event_id[event.id] = joined_at

            # 운영/참여 전체 조회 시에는 운영 이벤트와 중복 제거(운영 우선)
            if normalized_role_scope is None and operating_events:
                operating_event_ids = {event.id for event in operating_events}
                participating_events = [event for event in participating_events if event.id not in operating_event_ids]

            participating_events.sort(
                key=lambda event: _participating_sort_key(
                    event,
                    now_dt=now_dt,
                    registered_at=participating_registered_at_by_event_id.get(event.id or -1),
                )
            )

        async def render_events(
            events: list[Event],
            *,
            operator_event_ids: set[int],
            participant_event_ids: set[int],
        ) -> list[EventProposalResponse]:
            context_by_event_id = await _build_event_response_context(
                session,
                events=events,
                user_id=user_id,
                operator_event_ids=operator_event_ids,
                participant_event_ids=participant_event_ids,
            )
            return [
                _event_to_response(
                    event,
                    viewer_user_id=user_id,
                    **context_by_event_id.get(event.id, {}),
                )
                for event in events
            ]

        def log_response(response: list[EventProposalResponse]) -> None:
            logger.info(
                "EVENTS_ME_LIST user_id=%s role_scope=%s roleScope=%s scope=%s normalized_scope=%s "
                "operating_count=%s participating_count=%s response_count=%s first_event_ids=%s first_next_steps=%s",
                user_id,
                raw_role_scope,
                raw_role_scope_camel,
                raw_scope,
                normalized_role_scope or "all",
                len(operating_events),
                len(participating_events),
                len(response),
                [event.id for event in response[:5]],
                [event.next_step for event in response[:5]],
            )

        if normalized_role_scope == "operating":
            response = await render_events(
                operating_events,
                operator_event_ids={event.id for event in operating_events},
                participant_event_ids=set(),
            )
            log_response(response)
            return response
        if normalized_role_scope == "participating":
            response = await render_events(
                participating_events,
                operator_event_ids=set(),
                participant_event_ids={event.id for event in participating_events},
            )
            log_response(response)
            return response

        merged = operating_events + participating_events
        merged = _dedupe_events_by_identity(merged)
        response = await render_events(
            merged,
            operator_event_ids={event.id for event in operating_events},
            participant_event_ids={event.id for event in participating_events},
        )
        log_response(response)
        return response
    return []


@router.get(
    "/recommended-spaces",
    response_model=EventRecommendedSpaceListResponse,
    description=(
        "이벤트 제안 시작 화면용 추천 공간 목록 조회 API.\n\n"
        "추천 규칙:\n"
        "0) 공간 등록이 완료된 공간(`spaces.status=completed`)만 대상\n"
        "1) `district` 또는 `latitude`/`longitude`로 해석한 현재·검색 위치의 시·군·구와 주소가 일치하는 공간만 반환\n"
        "2) 위치 파라미터가 없으면 사용자 프로필 지역(`users.region`)을 시·군·구로 해석\n"
        "3) 내가 이미 제안했던 공간, 내가 소유한 공간은 제외\n"
        "4) 시·군·구 내 후보가 없으면 빈 목록을 반환하며 다른 지역 공간으로 보충하지 않음"
    ),
    openapi_extra={"summary": "이벤트 제안용 추천 공간 조회", "x-summary-kr": "이벤트 제안용 추천 공간 조회"},
)
async def list_recommended_spaces_for_event_proposal(
    district: str | None = Query(
        None,
        max_length=100,
        description="추천 기준 시·군·구. 검색 위치를 선택한 경우 우선 전달. 예: 강남구, 미추홀구",
    ),
    latitude: float | None = Query(
        None,
        ge=-90,
        le=90,
        description="현재 위치 위도. longitude와 함께 전달하면 카카오 좌표 API로 시·군·구를 해석",
    ),
    longitude: float | None = Query(
        None,
        ge=-180,
        le=180,
        description="현재 위치 경도. latitude와 함께 전달하면 카카오 좌표 API로 시·군·구를 해석",
    ),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])

    if (latitude is None) != (longitude is None):
        raise HTTPException(
            status_code=422,
            detail={"code": "RECOMMENDATION_LOCATION_INCOMPLETE", "content": "latitude와 longitude는 함께 전달해야 합니다."},
        )

    user_stmt = select(User).where(User.id == user_id, User.deleted_at.is_(None))
    user_res = await db.execute(user_stmt)
    user = user_res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "content": "사용자를 찾을 수 없습니다."})

    region = (getattr(user, "region", None) or "").strip()
    selected_district = _normalize_recommendation_district(district)
    if selected_district is None and latitude is not None and longitude is not None:
        resolved_district, _ = await kakao_map_client.coordinate_to_district(latitude, longitude)
        selected_district = _normalize_recommendation_district(resolved_district)
    if selected_district is None:
        selected_district = _normalize_recommendation_district(region)

    # 위치를 해석할 수 없으면 전역 추천으로 넓히지 않는다.
    if selected_district is None:
        return EventRecommendedSpaceListResponse(region=region or None, district=None, radius_km=0.0, items=[])

    proposed_space_stmt = (
        select(Event.space_id)
        .where(
            Event.proposer_id == user_id,
            Event.deleted_at.is_(None),
        )
        .distinct()
    )
    proposed_space_res = await db.execute(proposed_space_stmt)
    proposed_space_ids = {int(row[0]) for row in proposed_space_res.all() if row and row[0] is not None}

    excluded_owner_ids = {str(user_id), f"u_{user_id}"}

    base_stmt = (
        select(Space)
        .where(
            Space.deleted_at.is_(None),
            Space.status == "completed",
            provider_available(),
            Space.id.notin_(proposed_space_ids) if proposed_space_ids else True,
            Space.owner_id.notin_(list(excluded_owner_ids)),
        )
        .order_by(Space.rating.desc(), Space.id.desc())
    )
    base_res = await db.execute(base_stmt)
    all_candidates = list(base_res.scalars().all())

    ranked_candidates: list[tuple[Space, float | None]] = []
    for space in all_candidates:
        if not _space_matches_recommendation_district(space, selected_district):
            continue
        distance = None
        if latitude is not None and longitude is not None:
            coordinate = _extract_space_lat_lng(space)
            if coordinate is not None:
                distance = _haversine_km(latitude, longitude, coordinate[0], coordinate[1])
        ranked_candidates.append((space, distance))

    # 현재 위치 좌표가 있으면 거리순, 그렇지 않으면 기존 평점/등록순을 유지한다.
    ranked_candidates.sort(
        key=lambda item: (
            item[1] is None,
            item[1] if item[1] is not None else float("inf"),
            -(item[0].rating or 0),
            -int(item[0].id),
        )
    )
    selected_items = [
        EventRecommendedSpaceItem(
            space_id=int(space.id),
            name=space.name,
            address=space.address,
            space_type=space.space_type,
            max_capacity=space.max_capacity,
            distance_km=round(distance, 2) if distance is not None else None,
            recommendation_reason="DISTRICT_MATCH",
        )
        for space, distance in ranked_candidates[:5]
    ]

    return EventRecommendedSpaceListResponse(
        region=region or None,
        district=selected_district,
        radius_km=0.0,
        items=selected_items,
    )


@router.get(
    "/search",
    response_model=EventSearchListResponse,
    description=(
        "[A1, A10, A10_1] 메인 탐색 화면 이벤트 검색/목록 API.\n"
        "- q는 빈 문자열 또는 미전달 가능. 빈 검색어면 기본 이벤트 목록을 반환합니다.\n"
        "- 검색 대상: 이벤트 제목(title), 이벤트 설명(purpose)\n"
        "- 상세 필터: date_filter(전체/오늘/이번 주/모집 중/종료), categories(활동 유형), fee_type(무료/유료), 거리\n"
        "- q 또는 카테고리/날짜/요금 필터가 있으면 위치 반경은 결과 제외 조건으로 쓰지 않고 distance_km 표시/가까운순 정렬용으로만 사용합니다.\n"
        "- 정렬: registered_desc(등록순 최신), start_date_asc(일정 빠른순), distance_asc(가까운순), relevance(키워드 관련도)\n"
        "- 노출 범위: 공개 가능한 라이프사이클 이벤트만 반환\n"
        "- fee_type은 현재 별도 참가비 필드가 없어 이벤트 결제 예상금액(final_amount) 기준으로 free/paid를 산출합니다."
    ),
    openapi_extra={"summary": "이벤트 검색", "x-summary-kr": "이벤트 검색"},
)
async def search_events(
    q: str | None = Query(None, description="검색어(이벤트 제목/설명). 없거나 빈 문자열이면 기본 이벤트 목록."),
    limit: int = Query(5, ge=1, le=50, description="페이지 크기"),
    offset: int = Query(0, ge=0, description="페이지 오프셋"),
    latitude: float | None = Query(None, description="현재 위치 위도. 거리 필터/가까운순 정렬 시 longitude와 함께 전달."),
    longitude: float | None = Query(None, description="현재 위치 경도. 거리 필터/가까운순 정렬 시 latitude와 함께 전달."),
    distance_km: float | None = Query(None, ge=0.1, le=50, description="검색 반경(km). latitude, longitude와 함께 전달."),
    date_filter: Literal["all", "today", "this_week", "recruiting", "ended"] = Query(
        "all",
        description="이벤트 날짜 필터: all=전체, today=오늘, this_week=오늘부터 7일, recruiting=모집 중/진행 가능 상태, ended=종료",
    ),
    categories: list[str] = Query(
        default_factory=list,
        description="활동 유형 필터(복수 가능): 공연, 워크숍, 파티, 토론, 마켓, 회의, 축제, 독서모임",
    ),
    fee_type: Literal["all", "free", "paid"] = Query("all", description="참가 조건 필터. all=전체, free=무료, paid=유료"),
    sort: Literal["registered_desc", "created_desc", "start_date_asc", "distance_asc", "relevance"] = Query(
        "registered_desc",
        description="정렬: registered_desc/created_desc=등록순 최신, start_date_asc=일정 빠른순, distance_asc=가까운순, relevance=검색 관련도",
    ),
    db: AsyncSession = Depends(get_async_db),
):
    keyword = (q or "").strip()
    keyword_like = f"%{keyword}%"
    keyword_prefix_like = f"{keyword}%"
    space_keyword_condition = Event.space.has(
        or_(
            Space.name.ilike(keyword_like),
            Space.address.ilike(keyword_like),
            Space.address_detail.ilike(keyword_like),
            Space.zip_code.ilike(keyword_like),
        )
    )
    hidden_lifecycle_statuses = [
        EVENT_LIFECYCLE_PROPOSED,
        EVENT_LIFECYCLE_POLICY_UNDER_REVIEW,
        EVENT_LIFECYCLE_APPROVED,
        EVENT_LIFECYCLE_PAYMENT_PENDING,
        EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS,
        EVENT_LIFECYCLE_LIGHT_DELIBERATION_REQUIRED,
        EVENT_LIFECYCLE_GENERAL_DELIBERATION_REQUIRED,
        EVENT_LIFECYCLE_DELIBERATION_IN_PROGRESS,
        EVENT_LIFECYCLE_CANCELLED,
        EVENT_LIFECYCLE_REJECTED,
        EVENT_LIFECYCLE_FAILED,
        EVENT_LIFECYCLE_EXPIRED_UNPAID,
    ]
    conditions = [
        Event.deleted_at.is_(None),
        Event.space.has(provider_available()),
        Event.lifecycle_status.notin_(hidden_lifecycle_statuses),
    ]
    if keyword:
        conditions.append(
            or_(
                Event.title.ilike(keyword_like),
                Event.purpose.ilike(keyword_like),
                space_keyword_condition,
            )
        )

    order_by = [Event.created_at.desc(), Event.id.desc()]
    if keyword and sort == "relevance":
        rank_expr = case(
            (Event.title.ilike(keyword_prefix_like), 0),
            (Event.title.ilike(keyword_like), 1),
            (Event.purpose.ilike(keyword_like), 2),
            (Event.space.has(Space.name.ilike(keyword_prefix_like)), 3),
            (space_keyword_condition, 4),
            else_=5,
        )
        order_by = [rank_expr.asc(), Event.created_at.desc(), Event.id.desc()]
    elif sort == "start_date_asc":
        order_by = [Event.activity_date.asc(), Event.start_time.asc(), Event.id.desc()]

    stmt = (
        select(Event)
        .where(*conditions)
        .options(
            selectinload(Event.space).selectinload(Space.space_images),
            selectinload(Event.payments),
        )
        .order_by(*order_by)
    )
    result = await db.execute(stmt)
    events = list(result.scalars().unique().all())

    today = _now_utc_naive().date()
    week_end = today + timedelta(days=6)
    requested_categories = {c.strip() for c in categories if c and c.strip()}
    search_mode = bool(keyword or requested_categories or date_filter != "all" or fee_type != "all")
    effective_distance_km = None if search_mode else distance_km

    def event_date_range(event: Event) -> tuple[date | None, date | None]:
        try:
            start = datetime.strptime(event.activity_date, "%Y-%m-%d").date() if event.activity_date else None
        except ValueError:
            start = None
        try:
            end = datetime.strptime(event.activity_end_date, "%Y-%m-%d").date() if event.activity_end_date else start
        except ValueError:
            end = start
        return start, end

    def event_fee_type(event: Event) -> str:
        for payment in getattr(event, "payments", []) or []:
            try:
                if float(payment.final_amount or 0) > 0:
                    return "paid"
            except (TypeError, ValueError):
                continue
        return "free"

    filtered_events: list[tuple[Event, float | None, str]] = []
    for event in events:
        event_categories = [str(c).strip() for c in (event.categories or []) if str(c).strip()]
        if requested_categories and not requested_categories.intersection(event_categories):
            continue

        start_date, end_date = event_date_range(event)
        if date_filter == "today":
            if start_date is None or end_date is None or not (start_date <= today <= end_date):
                continue
        elif date_filter == "this_week":
            if start_date is None or end_date is None or not (start_date <= week_end and end_date >= today):
                continue
        elif date_filter == "recruiting":
            recruitable_statuses = {
                EVENT_LIFECYCLE_PAYMENT_COMPLETED,
                EVENT_LIFECYCLE_EVENT_IN_PROGRESS,
            }
            if event.lifecycle_status not in recruitable_statuses:
                continue
            if end_date is not None and end_date < today:
                continue
        elif date_filter == "ended":
            if event.lifecycle_status != EVENT_LIFECYCLE_EVENT_COMPLETED and (end_date is None or end_date >= today):
                continue

        calculated_fee_type = event_fee_type(event)
        if fee_type != "all" and calculated_fee_type != fee_type:
            continue

        calculated_distance: float | None = None
        if latitude is not None and longitude is not None:
            coord = _extract_space_lat_lng(event.space) if event.space else None
            if coord is None:
                if effective_distance_km is not None or sort == "distance_asc":
                    continue
            else:
                calculated_distance = round(_haversine_km(latitude, longitude, coord[0], coord[1]), 2)
                if effective_distance_km is not None and calculated_distance > effective_distance_km:
                    continue

        filtered_events.append((event, calculated_distance, calculated_fee_type))

    deduped_filtered_events: dict[tuple[Any, ...], tuple[Event, float | None, str]] = {}
    for item in filtered_events:
        key = _event_duplicate_key(item[0])
        current = deduped_filtered_events.get(key)
        if current is None or _event_dedupe_rank(item[0]) > _event_dedupe_rank(current[0]):
            deduped_filtered_events[key] = item
    filtered_events = list(deduped_filtered_events.values())

    if sort == "distance_asc":
        filtered_events.sort(
            key=lambda item: (
                item[1] is None,
                item[1] if item[1] is not None else float("inf"),
                item[0].created_at or datetime.min,
            )
        )

    total_count = len(filtered_events)
    page_events = filtered_events[offset : offset + limit]

    items: list[EventSearchItem] = []
    for event, calculated_distance, calculated_fee_type in page_events:
        items.append(
            EventSearchItem(
                event_id=int(event.id),
                title=event.title,
                purpose=event.purpose,
                categories=[str(c) for c in (event.categories or []) if str(c).strip()],
                expected_participants=event.expected_participants,
                participation_mode=event.participation_mode,
                fee_type=calculated_fee_type,
                distance_km=calculated_distance,
                space_id=int(event.space_id),
                space_name=event.space.name if event.space else None,
                space_address=event.space.address if event.space else None,
                space_coordinate=_space_coordinate_payload(event.space),
                activity_date=event.activity_date,
                activity_end_date=event.activity_end_date,
                start_time=event.start_time,
                end_time=event.end_time,
                activity_start_at=event.activity_start_at,
                activity_end_at=event.activity_end_at,
                status=_event_response_policy_status(event),  # type: ignore[arg-type]
                lifecycle_status=event.lifecycle_status,
                thumbnail_url=_event_thumbnail_url(event),
                created_at=event.created_at,
                **event_link_pair(event.id),
            )
        )

    return EventSearchListResponse(
        query=keyword,
        items=items,
        total_count=total_count,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{event_id}",
    response_model=EventProposalResponse,
    description=(
        "이벤트 단건 상세 조회 API.\n\n"
        "알림 target_endpoint 및 목록 카드 재진입에서 사용하는 범용 이벤트 상세 경로입니다. "
        "`/api/events/me` 목록과 같은 EventProposalResponse 스키마를 반환합니다."
    ),
    openapi_extra={"summary": "이벤트 상세 조회", "x-summary-kr": "이벤트 상세 조회"},
)
async def get_event_detail(
    event_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    stmt = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(selectinload(Event.payments), selectinload(Event.deliberation), selectinload(Event.space))
    )
    result = await db.execute(stmt)
    event = result.scalar_one_or_none()
    if not event:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})

    from app.services.space_provider_availability_service import space_readable
    readable = await db.scalar(select(Space.id).where(Space.id == event.space_id, space_readable(user_id)))
    if readable is None:
        raise HTTPException(404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})

    operator_event_ids: set[int] = set()
    participant_event_ids: set[int] = set()
    if int(event.proposer_id) == user_id:
        operator_event_ids.add(int(event.id))

    participant_stmt = select(EventParticipant.application_status).where(
        EventParticipant.event_id == event_id,
        EventParticipant.user_id == user_id,
        EventParticipant.deleted_at.is_(None),
    ).order_by(EventParticipant.id.desc()).limit(1)
    application_status = (await db.execute(participant_stmt)).scalar_one_or_none()
    if application_status in {"APPLIED", "APPROVED"}:
        participant_event_ids.add(int(event.id))

    context_by_event_id = await _build_event_response_context(
        db,
        events=[event],
        user_id=user_id,
        operator_event_ids=operator_event_ids,
        participant_event_ids=participant_event_ids,
    )
    return _event_to_response(
        event,
        viewer_user_id=user_id,
        my_application_status=application_status,
        reservation_contact=reservation_contact_for_owner(event, event.space, user_id),
        **context_by_event_id.get(event.id, {}),
    )


@router.post(
    "/{event_id}/runtime/early-end",
    response_model=EarlyEventEndResponse,
    summary="모임 제안자 조기 종료",
)
async def early_end_event(
    event_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    await policy_lock(db)
    event = (await db.execute(select(Event).where(
        Event.id == event_id, Event.deleted_at.is_(None),
    ).with_for_update())).scalar_one_or_none()
    if event is None:
        raise HTTPException(404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
    if int(event.proposer_id) != int(user_data["user_id"]):
        raise HTTPException(403, detail={"code": "EVENT_EARLY_END_FORBIDDEN", "content": "모임 제안자만 조기 종료할 수 있습니다."})
    if event.lifecycle_status == EVENT_LIFECYCLE_EVENT_COMPLETED:
        return EarlyEventEndResponse(event_id=event_id, early_ended_at=event.early_ended_at, already_ended=True)

    now = _now_utc_naive()
    if event.lifecycle_status not in {EVENT_LIFECYCLE_PAYMENT_COMPLETED, EVENT_LIFECYCLE_EVENT_IN_PROGRESS} or (
        _event_runtime_time_state(event, now_dt=now) != "in_use"
    ):
        raise HTTPException(409, detail={"code": "EVENT_EARLY_END_NOT_AVAILABLE", "content": "이용 중인 모임만 조기 종료할 수 있습니다."})

    await db.execute(select(Space.id).where(Space.id == event.space_id).with_for_update())
    await release_remaining_event_occupancy(db, event_id, ended_at=now)
    await complete_event_early(db, event, now=now)
    await db.commit()
    return EarlyEventEndResponse(event_id=event_id, early_ended_at=now, already_ended=False)


@router.get(
    "/{event_id}/runtime/qr-code",
    response_model=EventRuntimeQrResponse,
    description=(
        "[운영자 화면] FE가 QR 이미지를 직접 생성할 수 있도록 QR 인코딩 값을 조회합니다.\n"
        "- 기본 동작: 현재 활성 QR 토큰을 반환\n"
        "- 기본 카메라에서도 읽을 수 있는 QR은 qr_app_link(HTTPS)를 인코딩합니다. qr_content는 기존 인앱 스캐너용 JSON입니다.\n"
        "- 활성 토큰이 없거나 만료 시: 새 토큰을 발급해 반환\n"
        "- refresh=true: 기존 활성 토큰을 비활성화하고 새 토큰 재발급"
    ),
    openapi_extra={"summary": "이벤트 런타임 QR 조회(인코딩 값 제공)", "x-summary-kr": "이벤트 런타임 QR 조회(인코딩 값 제공)"},
)
async def get_event_runtime_qr(
    event_id: int,
    expires_minutes: int = Query(180, ge=5, le=1440, description="QR 유효시간(분)"),
    refresh: bool = Query(False, description="true면 기존 활성 QR 무효화 후 재발급"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    stmt = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(selectinload(Event.space))
    )
    event_result = await db.execute(stmt)
    event = event_result.scalar_one_or_none()
    if not event:
        raise HTTPException(
            status_code=404,
            detail={"code": "EVENT_NOT_FOUND", "content": f"이벤트를 찾을 수 없습니다. (event_id={event_id})"},
        )
    if not event.space:
        raise HTTPException(
            status_code=404,
            detail={"code": "EVENT_SPACE_NOT_FOUND", "content": f"이벤트에 연결된 공간 정보를 찾을 수 없습니다. (event_id={event_id})"},
        )

    is_owner = event.space.owner_id == f"u_{user_id}"
    is_proposer = event.proposer_id == user_id
    if not (is_owner or is_proposer):
        raise HTTPException(status_code=403, detail={"code": "EVENT_FORBIDDEN", "content": "운영자만 QR 코드를 생성할 수 있습니다."})

    now = datetime.utcnow()
    active_stmt = (
        select(EventRuntimeQrCode)
        .where(
            EventRuntimeQrCode.event_id == event_id,
            EventRuntimeQrCode.is_active.is_(True),
            EventRuntimeQrCode.deleted_at.is_(None),
        )
        .order_by(EventRuntimeQrCode.id.desc())
    )
    active_result = await db.execute(active_stmt)
    active_row = active_result.scalars().first()

    should_rotate = refresh
    if active_row is None:
        should_rotate = True
    elif active_row.expires_at and active_row.expires_at < now:
        should_rotate = True

    if should_rotate:
        deactivate_stmt = select(EventRuntimeQrCode).where(
            EventRuntimeQrCode.event_id == event_id,
            EventRuntimeQrCode.is_active.is_(True),
            EventRuntimeQrCode.deleted_at.is_(None),
        )
        deactivate_result = await db.execute(deactivate_stmt)
        for row in deactivate_result.scalars().all():
            row.is_active = False

        qr_token = secrets.token_urlsafe(24)
        expires_at = datetime.utcnow() + timedelta(minutes=expires_minutes)
        qr_row = EventRuntimeQrCode(
            event_id=event_id,
            issued_by_user_id=user_id,
            qr_token=qr_token,
            expires_at=expires_at,
            is_active=True,
            payload={"event_id": event_id},
        )
        db.add(qr_row)
        await db.commit()
    else:
        qr_token = active_row.qr_token
        expires_at = active_row.expires_at

    qr_scan_endpoint = f"/api/events/runtime/qr-checkin?qr_token={qr_token}"
    qr_content = json.dumps(
        {
            "qr_token": qr_token,
            "scan_endpoint": qr_scan_endpoint,
        },
        ensure_ascii=False,
    )
    app_link = qr_entry_link()

    return EventRuntimeQrResponse(
        event_id=event_id,
        qr_token=qr_token,
        qr_scan_endpoint=qr_scan_endpoint,
        qr_content=qr_content,
        qr_app_link=f"{app_link}#qr_token={qr_token}" if app_link and urlsplit(app_link).scheme == "https" else None,
        expires_at=expires_at,
    )


async def _prepare_qr_checkin_participant(
    db: AsyncSession, event: Event, user_id: int, *, record_audit: bool = True,
) -> EventParticipant | None:
    # Include cancelled/deleted rows: QR must not resurrect an ended application
    # or violate the unique (event_id, user_id) constraint.
    participant = (await db.execute(select(EventParticipant).where(
        EventParticipant.event_id == event.id, EventParticipant.user_id == user_id,
    ))).scalar_one_or_none()
    if participant is not None:
        if participant.deleted_at is not None or participant.application_status not in {"APPLIED", "APPROVED"}:
            raise HTTPException(409, detail={"code": "EVENT_PARTICIPATION_NOT_ACTIVE",
                "reason_code": "APPLICATION_CANCELLED" if participant.deleted_at is not None or participant.application_status == "CANCELLED" else (
                    "APPLICATION_REJECTED" if participant.application_status == "REJECTED" else "APPLICATION_INACTIVE"),
                "content": "종료되거나 거절된 참여 신청은 QR로 다시 활성화할 수 없습니다. 참여 신청 상태를 확인해주세요."})
        await enforce_confirmed_trade_access(db, int(event.id), user_id, 'qr_checkin_event', commit_audit=False, record_audit=record_audit)
        return participant

    if event.reservation_type != "MEETING":
        raise HTTPException(403, detail={"code": "ONSITE_PARTICIPATION_NOT_ALLOWED", "content": "공간 단독 예약은 현장 모임 참여를 지원하지 않습니다."})
    context = await assert_transaction_allowed(db, int(event.id), user_id)
    await assert_counterparties_allowed(db, [context['proposer_id'], context['owner_id']])
    applicant = await db.get(User, user_id)
    if applicant is None or applicant.deleted_at is not None or getattr(applicant.status, 'value', applicant.status) != "ACTIVE":
        raise HTTPException(403, detail={"code": "SIGNUP_INCOMPLETE", "content": "가입 완료 후 현장 참여가 가능합니다."})
    state = await consent_status(db, user_id)
    if state['required_consent_missing']:
        raise HTTPException(403, detail={"code": "REQUIRED_TERMS_CONSENT_REQUIRED", "content": "필수 약관을 확인하고 동의해주세요.",
            "missing_term_keys": state['missing_term_keys'], "status_endpoint": "/api/terms/me/status"})
    unpaid = (await db.execute(select(EventPayment.id).where(
        EventPayment.event_id == event.id, EventPayment.user_id == user_id,
        EventPayment.deleted_at.is_(None), EventPayment.status != "COMPLETED",
    ))).first()
    if unpaid:
        raise HTTPException(403, detail={"code": "CONFIRMED_TRADE_REQUIRED", "reason_code": "PAYMENT_INCOMPLETE", "content": "기존 참여 결제 상태를 확인한 후 체크인해주세요."})
    current_count = int((await db.execute(select(func.coalesce(func.sum(EventParticipant.participant_count), 0)).where(
        EventParticipant.event_id == event.id, EventParticipant.deleted_at.is_(None),
        EventParticipant.application_status.in_(["APPLIED", "APPROVED"]),
    ))).scalar_one())
    if event.expected_participants <= current_count:
        raise HTTPException(409, detail={"code": "EVENT_PARTICIPANT_LIMIT_EXCEEDED", "content": "남은 참여 가능 인원을 초과했습니다.",
            "remaining_slots": 0, "requested_count": 1})
    return None


def _qr_time_bounds(event: Event) -> tuple[datetime, datetime] | None:
    window = _event_utc_window(event)
    if window is None:
        return None
    start, finish = window
    if getattr(event, "early_ended_at", None) is not None:
        finish = min(finish, event.early_ended_at)
    return start - timedelta(minutes=60), finish


def _assert_qr_usable(qr: EventRuntimeQrCode | None) -> None:
    reason = "QR_INVALID" if qr is None else (
        "QR_REVOKED" if qr.deleted_at is not None or not qr.is_active else
        "QR_EXPIRED" if qr.expires_at and qr.expires_at <= _now_utc_naive() else None
    )
    if reason:
        messages = {"QR_INVALID": "올바르지 않은 QR 코드입니다.", "QR_REVOKED": "더 이상 사용할 수 없는 QR입니다. 최신 QR을 다시 스캔해주세요.",
                    "QR_EXPIRED": "QR 코드가 만료되었습니다. 모임 제안자에게 새 QR을 요청해주세요."}
        raise HTTPException(404, detail={"code": "QR_NOT_FOUND", "reason_code": reason, "content": messages[reason]})


def _assert_qr_event_available(event: Event, user_id: int, response_locale: str) -> None:
    if int(event.proposer_id) == int(user_id):
        raise HTTPException(403, detail={"code": "HOST_QR_CHECKIN_NOT_ALLOWED", "reason_code": "HOST_QR_CHECKIN_NOT_ALLOWED",
            "content": "이벤트 제안자(운영자)는 본인 이벤트 QR 체크인을 할 수 없습니다."})
    now = _now_utc_naive()
    bounds = _qr_time_bounds(event)
    state = event.lifecycle_status
    if state in {"CANCELLED", "REJECTED"}:
        reason, ko, en = "EVENT_CANCELLED", "취소되거나 거절된 모임입니다.", "This event was cancelled or rejected."
    elif state == "EVENT_COMPLETED" or (bounds and now >= bounds[1]):
        reason, ko, en = "EVENT_ENDED", "이미 종료된 모임입니다.", "This event has ended."
    elif bounds is None:
        reason, ko, en = "EVENT_SCHEDULE_INVALID", "모임 일정을 확인할 수 없습니다.", "The event schedule is unavailable."
    elif state not in {"PAYMENT_COMPLETED", "EVENT_IN_PROGRESS"}:
        reason, ko, en = "EVENT_STATUS_NOT_READY", "체크인 가능한 모임 상태가 아닙니다.", "This event is not ready for check-in."
    elif now < bounds[0]:
        reason, ko, en = "CHECKIN_NOT_OPEN", "아직 체크인 시간이 아닙니다. 모임 시작 1시간 전부터 체크인할 수 있습니다.", "Check-in opens one hour before the event starts."
    else:
        return
    detail = {"code": "EVENT_CHECKIN_NOT_AVAILABLE", "reason_code": reason,
              "content": _pick_locale_text(response_locale, ko, en), "server_time": now.replace(tzinfo=UTC).isoformat()}
    if bounds:
        detail["checkin_available_at"] = bounds[0].replace(tzinfo=UTC).isoformat()
        detail["checkin_ends_at"] = bounds[1].replace(tzinfo=UTC).isoformat()
    raise HTTPException(409, detail=detail)


async def _qr_attendance(db: AsyncSession, event_id: int, user_id: int):
    return (await db.execute(select(EventAttendanceLog).where(
        EventAttendanceLog.event_id == event_id, EventAttendanceLog.user_id == user_id,
        EventAttendanceLog.deleted_at.is_(None),
    ).order_by(EventAttendanceLog.checked_in_at.desc(), EventAttendanceLog.id.desc()))).scalars().first()


@router.post("/runtime/qr-checkin/status", response_model=EventQrCheckInStatusResponse,
    summary="본인 QR 체크인 처리 결과 조회",
    description="통신 오류 후 본인의 출석 결과를 조회합니다. QR 만료·폐기 이후에도 조회할 수 있으며 체크인·참여·알림·DID 호출은 수행하지 않습니다. UNKNOWN은 실패나 미완료 확정이 아닙니다. event_id만 사용하는 경우 기존 본인 참여·출석 관계가 있어야 합니다.")
async def get_qr_checkin_status(
    request: EventQrCheckInStatusRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    token = _qr_token_from_checkin_request(request, None)
    event_id = request.event_id
    if token:
        qr = (await db.execute(select(EventRuntimeQrCode).where(EventRuntimeQrCode.qr_token == token))).scalar_one_or_none()
        if qr is None or (event_id is not None and event_id != qr.event_id):
            return EventQrCheckInStatusResponse(status="UNKNOWN")
        event_id = qr.event_id
    elif event_id is not None:
        attendance = await _qr_attendance(db, event_id, user_id)
        participant = (await db.execute(select(EventParticipant.id).where(
            EventParticipant.event_id == event_id, EventParticipant.user_id == user_id,
            EventParticipant.deleted_at.is_(None),
        ))).first()
        if attendance is None and participant is None:
            return EventQrCheckInStatusResponse(status="UNKNOWN")
    else:
        return EventQrCheckInStatusResponse(status="UNKNOWN")
    attendance = await _qr_attendance(db, event_id, user_id)
    if attendance is None:
        return EventQrCheckInStatusResponse(event_id=event_id, status="NOT_CHECKED_IN")
    return EventQrCheckInStatusResponse(event_id=event_id, attendance_id=attendance.id,
        status=attendance.status if attendance.status in {"CHECKED_IN", "CHECKED_OUT"} else "UNKNOWN",
        already_checked_in=attendance.status == "CHECKED_IN",
        checked_in_at=attendance.checked_in_at.replace(tzinfo=UTC) if attendance.checked_in_at else None,
        checked_out_at=attendance.checked_out_at.replace(tzinfo=UTC) if attendance.checked_out_at else None)


@router.post("/runtime/qr-checkin/preview", response_model=EventQrCheckInPreviewResponse,
    summary="QR 체크인 전 모임 확인", description="로그인 후 QR을 본문으로 전달합니다. QR·모임·참여 조건을 조회하며 참여·출석·알림·외부 증명 처리를 수행하지 않습니다. 확인 화면 없이 기존 POST /api/events/runtime/qr-checkin으로 이어서 요청할 수 있으며 최종 요청 시 다시 검증합니다.")
async def preview_qr_checkin_event(
    request: EventQrCheckInRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    token = _qr_token_from_checkin_request(request, None)
    if not token:
        raise HTTPException(400, detail={"code": "QR_TOKEN_REQUIRED", "content": "QR 토큰이 전달되지 않았습니다."})
    qr = (await db.execute(select(EventRuntimeQrCode).where(
        EventRuntimeQrCode.qr_token == token,
    ))).scalar_one_or_none()
    _assert_qr_usable(qr)
    event = (await db.execute(select(Event).where(Event.id == qr.event_id, Event.deleted_at.is_(None)))).scalar_one_or_none()
    if event is None:
        raise HTTPException(404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
    user_id = int(user_data["user_id"])
    _assert_qr_event_available(event, user_id, "ko")
    await _prepare_qr_checkin_participant(db, event, user_id, record_audit=False)
    space = await db.get(Space, event.space_id)
    checked_in = (await db.execute(select(EventAttendanceLog.id).where(
        EventAttendanceLog.event_id == event.id, EventAttendanceLog.user_id == user_id,
        EventAttendanceLog.status == "CHECKED_IN", EventAttendanceLog.deleted_at.is_(None),
    ))).first() is not None
    window = _event_utc_window(event)
    return EventQrCheckInPreviewResponse(
        event_id=event.id, event_title=event.title, space_name=space.name if space else "",
        starts_at=window[0].replace(tzinfo=UTC) if window else None,
        ends_at=window[1].replace(tzinfo=UTC) if window else None,
        qr_expires_at=qr.expires_at.replace(tzinfo=UTC) if qr.expires_at else None,
        already_checked_in=checked_in, requires_confirmation=not checked_in,
        requires_checkin_request=not checked_in,
        checkin_available_at=_qr_time_bounds(event)[0].replace(tzinfo=UTC),
    )


@router.post(
    "/runtime/qr-checkin",
    response_model=EventQrCheckInResponse,
    description=(
        "[참여자 화면] QR 스캔 후 호출되는 체크인 API. 참여자 등록(EventParticipant)과 입장 로그를 생성합니다.\n"
        "- 앱 링크에서 읽은 qr_token을 요청 본문에 보냅니다. QR URL 전체를 본문 qr_content 또는 qr_token으로 전달할 수 있습니다.\n"
        "- Android 앱 열기 호환: <APP_DEEP_LINK_SCHEME>://entry/check-in?qr_token=TOKEN 형식도 요청 본문 qr_token으로 전달할 수 있습니다. 외부 호스트 URL은 허용하지 않습니다.\n"
        "- 사전 신청이 없는 회원도 현장 참여 가능합니다. 가입·필수 약관·차단·제재·잔여 정원을 확인하고 1인 참여 등록과 체크인을 함께 처리합니다.\n"
        "- 기획 확정 기준: 현장 참여자는 모임별 수칙·취소정책 추가 동의 대상에서 제외합니다. QR만 전달하면 되며 해당 동의를 임의로 true로 저장하지 않습니다. 가입 필수 약관은 그대로 적용합니다.\n"
        "- 기존 참여자는 동의 필드 추가 없이 체크인 가능하며, 취소·거절·미완료 참여 결제를 QR로 우회할 수 없습니다. 유료 공간은 개최자의 기존 결제·DID 검증 기준을 유지하고 현장 참여자 결제를 자동 생성하지 않습니다.\n"
        "- 중복·동시 스캔은 기존 참여·입장 기록을 반환합니다.\n"
        "- 검증: 이벤트 제안자(운영자 본인)는 QR 체크인 불가\n"
        "- 검증: 모임 시작 60분 전부터 예약 종료 또는 조기 종료 시각 직전까지 QR 체크인 가능\n"
        "- DID: 이벤트 개최자의 완료 결제/사용증명 발급 응답에서 받은 vcType으로 VP 검증을 통과해야 체크인 가능하며, 검증 결과를 출석 로그 메타데이터에 기록"
    ),
    openapi_extra={"summary": "이벤트 QR 체크인", "x-summary-kr": "이벤트 QR 체크인"},
)
async def qr_checkin_event(
    request: EventQrCheckInRequest | None = Body(None),
    qr_token: str | None = Query(None, description="QR 토큰. QR 생성 응답의 scan_endpoint를 그대로 호출하는 경우 사용"),
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    now = datetime.utcnow()
    response_locale = _response_locale(locale, accept_language)
    checkin_source, notification_id = _checkin_request_context(request)
    qr_token = _qr_token_from_checkin_request(request, qr_token)
    if not qr_token:
        exc = HTTPException(
            status_code=400,
            detail={"code": "QR_TOKEN_REQUIRED", "content": "QR 토큰이 전달되지 않았습니다."},
        )
        _log_event_checkin_failure(
            user_id=user_id,
            event_id=None,
            checkin_source=checkin_source,
            notification_id=notification_id,
            qr_token_present=False,
            exc=exc,
        )
        raise exc

    qr_stmt = select(EventRuntimeQrCode).where(
        EventRuntimeQrCode.qr_token == qr_token,
    )
    qr_result = await db.execute(qr_stmt)
    qr_row = qr_result.scalar_one_or_none()
    try:
        _assert_qr_usable(qr_row)
    except HTTPException as exc:
        _log_event_checkin_failure(user_id=user_id, event_id=None, checkin_source=checkin_source,
            notification_id=notification_id, qr_token_present=True, exc=exc)
        raise

    await policy_lock(db)
    event_stmt = select(Event).where(Event.id == qr_row.event_id, Event.deleted_at.is_(None)).with_for_update().execution_options(populate_existing=True)
    event_result = await db.execute(event_stmt)
    event = event_result.scalar_one_or_none()
    if event is None:
        exc = HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
        _log_event_checkin_failure(
            user_id=user_id,
            event_id=int(qr_row.event_id),
            checkin_source=checkin_source,
            notification_id=notification_id,
            qr_token_present=True,
            exc=exc,
        )
        raise exc

    await db.refresh(qr_row, with_for_update=True)
    _assert_qr_usable(qr_row)

    try:
        _assert_qr_event_available(event, user_id, response_locale)
    except HTTPException as exc:
        _log_event_checkin_failure(user_id=user_id, event_id=int(event.id), checkin_source=checkin_source,
            notification_id=notification_id, qr_token_present=True, exc=exc)
        raise

    participant = await _prepare_qr_checkin_participant(db, event, user_id)
    existing_attendance = await _qr_attendance(db, event.id, user_id)
    if existing_attendance is not None and existing_attendance.status == "CHECKED_IN":
        await db.commit()  # Retain any existing confirmed-trade access audit.
        return EventQrCheckInResponse(event_id=event.id, event_participant_id=participant.id,
            checked_in_at=existing_attendance.checked_in_at, status="CHECKED_IN",
            participant_created=False, already_checked_in=True)
    if participant is None:
        await assert_new_reservation_allowed(db, event.space_id)
    did_usage_verify = await verify_usage_proof_for_event_user(event.id, int(event.proposer_id), db=db)
    if did_usage_verify.get("success") is not True:
        if config.DID_ALLOW_USAGE_PROOF_BYPASS_ON_DEV:
            did_usage_verify = {
                **did_usage_verify,
                "success": True,
                "bypassed": True,
                "bypass_reason": "DID_USAGE_PROOF_VERIFY_FAILED_IN_DEV",
                "original_success": False,
            }
        else:
            exc = HTTPException(
                status_code=403,
                detail={
                    "code": "DID_USAGE_PROOF_VERIFICATION_FAILED",
                    "content": "이벤트 사용증명 검증에 실패해 QR 체크인을 진행할 수 없습니다.",
                    "verification": did_usage_verify,
                },
            )
            _log_event_checkin_failure(
                user_id=user_id,
                event_id=int(event.id),
                checkin_source=checkin_source,
                notification_id=notification_id,
                qr_token_present=True,
                exc=exc,
            )
            raise exc

    participant_created = False
    if participant is None:
        participant = EventParticipant(
            event_id=qr_row.event_id, user_id=user_id, participant_count=1,
            agreed_event_policy=False, agreed_rule_term_ids=[],
            applicant_contact_snapshot={"source": "ONSITE_QR"},
        )
        db.add(participant)
        await db.flush()
        participant_created = True
        await audit(db, None, 'QR_ONSITE_JOIN', user_id=user_id,
            details={'event_id': int(event.id), 'event_participant_id': int(participant.id),
                     'event_policy_consent_exempt': True})

    attendance_stmt = (
        select(EventAttendanceLog)
        .where(
            EventAttendanceLog.event_id == qr_row.event_id,
            EventAttendanceLog.user_id == user_id,
            EventAttendanceLog.status == "CHECKED_IN",
            EventAttendanceLog.deleted_at.is_(None),
        )
        .order_by(EventAttendanceLog.checked_in_at.desc())
    )
    attendance_result = await db.execute(attendance_stmt)
    attendance = attendance_result.scalars().first()
    if attendance is None:
        attendance = EventAttendanceLog(
            event_id=qr_row.event_id,
            user_id=user_id,
            event_participant_id=participant.id,
            source="QR",
            status="CHECKED_IN",
            checked_in_at=now,
            metadata_json={"qr_code_id": qr_row.id},
        )
        db.add(attendance)
    else:
        attendance.event_participant_id = participant.id

    metadata = _attendance_metadata(attendance)
    metadata.pop("qr_token", None)
    metadata["qr_code_id"] = qr_row.id
    metadata["did_usage_verify"] = did_usage_verify
    if participant_created:
        metadata["onsite_participation"] = True
    metadata["checkin_request"] = {
        "source": checkin_source,
        "notification_id": notification_id,
        "requested_at": now.isoformat(),
    }
    attendance.metadata_json = metadata

    if event and event.lifecycle_status not in {
        "CANCELLED",
        "FAILED",
        EVENT_LIFECYCLE_EVENT_COMPLETED,
    }:
        event.lifecycle_status = EVENT_LIFECYCLE_EVENT_IN_PROGRESS

    # QR 경유로 신규 참여자가 생긴 경우, 이벤트 제안자(운영자)에게 실시간 알림을 보냅니다.
    if participant_created and int(event.proposer_id) != int(user_id):
        requester_name = str(user_data.get("nickname") or user_data.get("email") or f"유저#{user_id}")
        await enqueue_push_notification(
            db,
            user_id=int(event.proposer_id),
            notification_type=PushNotificationType.EVENT_REVIEW_REQUEST,
            category="normal",
            action_code="EVENT_APPLICATION_RECEIVED",
            title="현장 참여 — QR 체크인이 완료됐어요",
            body=f"{requester_name}님이 {event.title} 이벤트에 참여했습니다.",
            target_endpoint=f"/api/events/{event.id}/runtime/host-dashboard",
            target_method="GET",
            target_params={"event_id": event.id},
            payload={"event_id": event.id, "applicant_user_id": int(user_id), "source": "QR_CHECKIN"},
        )

        if isinstance(event.expected_participants, int) and event.expected_participants > 0:
            participant_count_stmt = select(func.coalesce(func.sum(EventParticipant.participant_count), 0)).where(
                EventParticipant.event_id == event.id,
                EventParticipant.deleted_at.is_(None),
                EventParticipant.application_status.in_(["APPLIED", "APPROVED"]),
            )
            participant_count = int((await db.execute(participant_count_stmt)).scalar() or 0)
            if participant_count >= event.expected_participants:
                await enqueue_push_notification(
                    db,
                    user_id=int(event.proposer_id),
                    notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
                    category="normal",
                    action_code="EVENT_FULL",
                    title="이벤트 마감 — 정원이 모두 찼어요",
                    body=f"{event.title} 이벤트가 정원 {event.expected_participants}명으로 마감되었습니다.",
                    target_endpoint=f"/api/events/{event.id}/runtime/host-dashboard",
                    target_method="GET",
                    target_params={"event_id": event.id},
                    payload={
                        "event_id": event.id,
                        "participant_count": participant_count,
                        "expected_participants": event.expected_participants,
                    },
                )

    await db.commit()
    logger.info(
        "[EVENT_CHECKIN_SUCCESS] user_id=%s event_id=%s attendance_id=%s checkin_source=%s notification_id=%s participant_created=%s",
        user_id,
        event.id,
        attendance.id,
        checkin_source,
        notification_id,
        participant_created,
    )
    return EventQrCheckInResponse(
        event_id=qr_row.event_id,
        event_participant_id=participant.id,
        checked_in_at=attendance.checked_in_at,
        status=attendance.status,
        participant_created=participant_created,
    )


@router.get(
    "/{event_id}/runtime/host-dashboard",
    response_model=EventRuntimeHostDashboardResponse,
    description=(
        "[운영자 화면 #1: 체크인 대시보드]\n"
        "- 호출 시점: 진행중 이벤트 카드 클릭 직후\n"
        "- FE 용도: 상단 LIVE 카드, 현재 참여자 수, 최근 5분 체크인 수, 통계 카드/참여율/최근 활동 렌더링\n"
        "- 주요 응답 필드: current_participants, recent_checkins_5m, total_participants, checked_in_total, participation_rate, latest_activities"
    ),
    openapi_extra={"summary": "운영자 실시간 대시보드 조회", "x-summary-kr": "운영자 실시간 대시보드 조회"},
)
async def get_event_runtime_host_dashboard(
    event_id: int,
    recent_limit: int = Query(10, ge=1, le=30, description="최근 활동 로그 개수"),
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _response_locale(locale, accept_language)
    user_id = int(user_data["user_id"])
    event = await _assert_event_runtime_operator(db, event_id=event_id, user_id=user_id)

    now = datetime.utcnow()
    five_min_ago = now - timedelta(minutes=5)

    participant_count_stmt = select(func.count()).select_from(EventParticipant).where(
        EventParticipant.event_id == event_id,
        EventParticipant.deleted_at.is_(None),
        EventParticipant.application_status != "CANCELLED",
    )
    participant_count = int((await db.execute(participant_count_stmt)).scalar() or 0)

    checked_in_unique_stmt = (
        select(func.count(func.distinct(EventAttendanceLog.user_id)))
        .where(
            EventAttendanceLog.event_id == event_id,
            EventAttendanceLog.checked_in_at.is_not(None),
            EventAttendanceLog.deleted_at.is_(None),
        )
    )
    checked_in_total = int((await db.execute(checked_in_unique_stmt)).scalar() or 0)

    recent_checkins_stmt = select(func.count()).select_from(EventAttendanceLog).where(
        EventAttendanceLog.event_id == event_id,
        EventAttendanceLog.checked_in_at >= five_min_ago,
        EventAttendanceLog.deleted_at.is_(None),
    )
    recent_checkins_5m = int((await db.execute(recent_checkins_stmt)).scalar() or 0)

    attendance_rows_stmt = (
        select(EventAttendanceLog, User)
        .join(User, User.id == EventAttendanceLog.user_id)
        .where(
            EventAttendanceLog.event_id == event_id,
            EventAttendanceLog.deleted_at.is_(None),
            User.deleted_at.is_(None),
        )
        .order_by(EventAttendanceLog.checked_in_at.desc(), EventAttendanceLog.id.desc())
        .limit(recent_limit)
    )
    attendance_rows = (await db.execute(attendance_rows_stmt)).all()
    recent_activities: list[EventRuntimeRecentActivityItem] = []
    for log, user in attendance_rows:
        display_name = user.nickname or user.email
        recent_activities.append(
            EventRuntimeRecentActivityItem(
                type="CHECK_IN",
                label=_pick_locale_text(response_locale, f"{display_name}님 체크인", f"{display_name} checked in"),
                sub_label=_pick_locale_text(response_locale, "QR 체크인", "QR check-in"),
                occurred_at=log.checked_in_at,
            )
        )

    live_status = "LIVE"
    current_state = _event_runtime_time_state(event, now_dt=_now_utc_naive())
    if current_state in {"ended", "today_after_end"}:
        live_status = "ENDED"
    elif current_state in {"upcoming", "enterable"}:
        live_status = "UPCOMING"

    participation_rate = 0.0
    if event.expected_participants and event.expected_participants > 0:
        participation_rate = round((checked_in_total / event.expected_participants) * 100, 2)

    return EventRuntimeHostDashboardResponse(
        event_id=event.id,
        can_end_early=(
            int(event.proposer_id) == int(user_data["user_id"]) and current_state == "in_use"
            and event.lifecycle_status in {EVENT_LIFECYCLE_PAYMENT_COMPLETED, EVENT_LIFECYCLE_EVENT_IN_PROGRESS}
        ),
        early_ended_at=getattr(event, "early_ended_at", None),
        event_title=event.title,
        live_status=live_status,
        current_participants=checked_in_total,
        recent_checkins_5m=recent_checkins_5m,
        total_participants=participant_count,
        checked_in_total=checked_in_total,
        participation_rate=participation_rate,
        latest_activities=recent_activities,
    )


@router.get(
    "/{event_id}/runtime/issues/board",
    response_model=EventLiveIssueListResponse,
    description=(
        "[운영자 화면 #2: 실시간 피드백 리스트]\n"
        "- 호출 시점: 대시보드에서 '실시간 피드백' 진입 시\n"
        "- FE 용도: 상태별 카운트(신규/처리중/완료)와 필터 탭(전체/신규/처리중/완료) 구성\n"
        "- 롤 분기: role=HOST(운영자 권한), role=PARTICIPANT(참여자 권한)\n"
        "- 상태 필터: status_filter=ALL|NEW|IN_PROGRESS|RESOLVED|UNRESOLVABLE"
    ),
    openapi_extra={"summary": "실시간 피드백 보드 조회", "x-summary-kr": "실시간 피드백 보드 조회"},
)
async def get_event_live_issue_board(
    event_id: int,
    role: Literal["HOST", "PARTICIPANT"] = Query("HOST", description="조회 롤"),
    status_filter: Literal["ALL", "NEW", "IN_PROGRESS", "RESOLVED", "UNRESOLVABLE"] = Query("ALL", description="상태 필터"),
    limit: int = Query(50, ge=1, le=200),
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _response_locale(locale, accept_language)
    user_id = int(user_data["user_id"])
    if role == "HOST":
        await _assert_event_runtime_operator(db, event_id=event_id, user_id=user_id)
    else:
        await _assert_event_runtime_member(db, event_id=event_id, user_id=user_id)

    base_where = [
        EventLiveIssue.event_id == event_id,
        EventLiveIssue.deleted_at.is_(None),
        User.deleted_at.is_(None),
    ]
    if status_filter != "ALL":
        base_where.append(EventLiveIssue.status == status_filter)

    stmt = (
        select(EventLiveIssue, User)
        .join(User, User.id == EventLiveIssue.reporter_user_id)
        .where(*base_where)
        .order_by(EventLiveIssue.reported_at.desc(), EventLiveIssue.id.desc())
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()

    counts_stmt = (
        select(EventLiveIssue.status, func.count())
        .where(
            EventLiveIssue.event_id == event_id,
            EventLiveIssue.deleted_at.is_(None),
        )
        .group_by(EventLiveIssue.status)
    )
    counts_rows = (await db.execute(counts_stmt)).all()
    counts_map = {str(status): int(count) for status, count in counts_rows}

    items: list[EventLiveIssueItemResponse] = []
    for issue, user in rows:
        status_label, _ = _issue_status_label_and_theme(issue.status, response_locale)
        metadata = issue.metadata_json if isinstance(issue.metadata_json, dict) else {}
        category_code = _issue_effective_category_code(issue)
        items.append(
            EventLiveIssueItemResponse(
                issue_id=issue.id,
                category=_issue_category_label(category_code, response_locale),
                category_code=category_code,
                title=_issue_display_title(issue),
                description=issue.description,
                status=issue.status,
                reporter_name=user.nickname or user.email,
                reported_at=issue.reported_at,
                is_urgent=bool(metadata.get("is_urgent", False)),
                status_label=status_label,
                status_dot_color=_issue_status_dot_color(issue.status),
                action_note=metadata.get("action_note"),
                handled_by_user_id=metadata.get("handled_by_user_id") if isinstance(metadata.get("handled_by_user_id"), int) else None,
                handled_at=_parse_issue_metadata_datetime(metadata.get("handled_at")),
                resolution_result=metadata.get("resolution_result"),
                unresolvable_reason=metadata.get("unresolvable_reason"),
            )
        )

    return EventLiveIssueListResponse(
        items=items,
        total_count=len(items),
        new_count=counts_map.get("NEW", 0),
        in_progress_count=counts_map.get("IN_PROGRESS", 0),
        done_count=counts_map.get("RESOLVED", 0) + counts_map.get("UNRESOLVABLE", 0),
    )


@router.get(
    "/{event_id}/runtime/status",
    response_model=EventRuntimeStatusResponse,
    description="[공간이용 현황 화면] 참여자/제안자의 실시간 이용 현황(경과시간, 예약시간, 적용 규칙)을 조회합니다.",
    openapi_extra={"summary": "이벤트 런타임 현황 조회", "x-summary-kr": "이벤트 런타임 현황 조회"},
)
async def get_event_runtime_status(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    response_locale = _response_locale(locale, accept_language)
    event = await _assert_event_runtime_member(db, event_id=event_id, user_id=user_id)

    latest_attendance_stmt = (
        select(EventAttendanceLog)
        .where(
            EventAttendanceLog.event_id == event_id,
            EventAttendanceLog.user_id == user_id,
            EventAttendanceLog.deleted_at.is_(None),
        )
        .order_by(EventAttendanceLog.checked_in_at.desc(), EventAttendanceLog.id.desc())
    )
    latest_attendance = (await db.execute(latest_attendance_stmt)).scalars().first()
    checked_in_at = (
        latest_attendance.checked_in_at
        if latest_attendance and latest_attendance.status == "CHECKED_IN"
        else None
    )

    elapsed_seconds = 0
    if checked_in_at:
        elapsed_seconds = max(int((datetime.utcnow() - checked_in_at).total_seconds()), 0)

    checkout_submission_allowed = True
    checkout_block_code = None
    checkout_block_content = None
    latest_attendance_status = None

    if latest_attendance is None:
        checkout_submission_allowed = False
        checkout_block_code = "EVENT_CHECKIN_REQUIRED"
        checkout_block_content = str(_event_display_text("체크인 완료 후 셀프 체크아웃을 제출할 수 있습니다.", response_locale))
    else:
        latest_attendance_status = latest_attendance.status
        if latest_attendance.checked_out_at is not None or latest_attendance.status == "CHECKED_OUT":
            checkout_submission_allowed = False
            checkout_block_code = "EVENT_ALREADY_CHECKED_OUT"
            checkout_block_content = str(_event_display_text("이미 셀프 체크아웃이 완료되었습니다.", response_locale))

    return EventRuntimeStatusResponse(
        event_id=event.id,
        event_title=event.title,
        space_name=event.space.name,
        elapsed_seconds=elapsed_seconds,
        reserved_seconds=_reserved_seconds(event),
        checked_in_at=checked_in_at,
        latest_attendance_status=latest_attendance_status,
        checkout_submission_allowed=checkout_submission_allowed,
        checkout_block_code=checkout_block_code,
        checkout_block_content=checkout_block_content,
        rules=_runtime_rule_summary(event.space, response_locale),
    )


@router.get(
    "/{event_id}/fallout-guide",
    response_model=EventFalloutGuideResponse,
    description=(
        "[정책 2.7 Fallout(복구 경로) 가이드]\n"
        "- 목적: 결제 실패/숙의 마감/취소 등 정상 흐름 이탈 시 다음 행동을 명확히 안내\n"
        "- FE 용도: 페이지 상단 플래그(현재 상태 X, 다음 행동 Y, 목표 상태 Z) 렌더링\n"
        "- 범위: 이벤트 제안자 또는 이벤트 참여자"
    ),
    openapi_extra={
        "summary": "이벤트 Fallout 복구 가이드 조회",
        "x-summary-kr": "이벤트 Fallout 복구 가이드 조회",
        "x-policy-section": "2.7",
    },
)
async def get_event_fallout_guide(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    await _assert_event_runtime_member(db, event_id=event_id, user_id=user_id)

    stmt = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(
            selectinload(Event.deliberation),
            selectinload(Event.payments),
        )
    )
    event = (await db.execute(stmt)).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})

    payment = next((item for item in (event.payments or []) if item.user_id == user_id and item.deleted_at is None), None)
    return _build_event_fallout_guide(event=event, payment=payment, now_utc=datetime.utcnow(), locale=_response_locale(locale, accept_language))


@router.get(
    "/{event_id}/runtime/checkout",
    response_model=EventRuntimeCheckoutResponse,
    description=(
        "[셀프 체크아웃 결과 조회]\n"
        "- 호출 시점: 셀프 체크아웃 완료 후 결과 화면 진입 또는 추가 증빙 요청 푸시 클릭 시\n"
        "- FE 용도: 체크리스트, 메모, 업로드 사진, 사용 후 공간 상태 AI 검토 결과 렌더링\n"
        "- 비고: AI 검토는 참고용이며, 최신 출석 로그의 checkout 메타데이터를 반환합니다."
    ),
    openapi_extra={"summary": "셀프 체크아웃 결과 조회", "x-summary-kr": "셀프 체크아웃 결과 조회"},
)
async def get_event_runtime_checkout_result(
    event_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    await _assert_event_runtime_member(db, event_id=event_id, user_id=user_id)

    attendance_stmt = (
        select(EventAttendanceLog)
        .where(
            EventAttendanceLog.event_id == event_id,
            EventAttendanceLog.user_id == user_id,
            EventAttendanceLog.deleted_at.is_(None),
        )
        .order_by(EventAttendanceLog.checked_in_at.desc(), EventAttendanceLog.id.desc())
    )
    attendance = (await db.execute(attendance_stmt)).scalars().first()
    if attendance is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_ATTENDANCE_NOT_FOUND", "content": "체크인/체크아웃 기록을 찾을 수 없습니다."})

    return _checkout_response_from_attendance(attendance, event_id=event_id)


async def _submit_event_runtime_checkout_core(
    *,
    db: AsyncSession,
    event_id: int,
    user_id: int,
    data: str,
    image_files: list[UploadFile] | None,
    require_operator: bool,
) -> EventRuntimeCheckoutResponse:
    event = (
        await _assert_event_runtime_operator(db, event_id=event_id, user_id=user_id)
        if require_operator
        else await _assert_event_runtime_member(db, event_id=event_id, user_id=user_id)
    )
    request = _parse_runtime_checkout_request_data(data)
    filtered_files = _filter_checkout_image_files(image_files)
    is_event_proposer = event.proposer_id is not None and int(event.proposer_id) == int(user_id)
    if len(filtered_files) > MAX_CHECKOUT_IMAGE_COUNT:
        exc = HTTPException(status_code=400, detail={"code": "EVENT_CHECKOUT_IMAGE_LIMIT", "content": "체크아웃 사진은 최대 10장까지 업로드할 수 있습니다."})
        _log_event_flow_http_exception(action="event_runtime_checkout_submit", event_id=event_id, user_id=user_id, exc=exc)
        raise exc
    if is_event_proposer and len(filtered_files) < MIN_PROPOSER_CONDITION_REVIEW_IMAGE_COUNT:
        exc = HTTPException(
            status_code=422,
            detail={
                "code": "EVENT_PROPOSER_CHECKOUT_IMAGE_MINIMUM",
                "content": "이벤트 제안자의 공간 복원 AI 검토에는 사용 후 사진을 최소 2장 제출해야 합니다.",
                "minimum_image_count": MIN_PROPOSER_CONDITION_REVIEW_IMAGE_COUNT,
            },
        )
        _log_event_flow_http_exception(action="event_runtime_checkout_submit", event_id=event_id, user_id=user_id, exc=exc)
        raise exc

    checked_in_stmt = (
        select(EventAttendanceLog)
        .where(
            EventAttendanceLog.event_id == event_id,
            EventAttendanceLog.user_id == user_id,
            EventAttendanceLog.status == "CHECKED_IN",
            EventAttendanceLog.deleted_at.is_(None),
        )
        .order_by(EventAttendanceLog.checked_in_at.desc(), EventAttendanceLog.id.desc())
    )
    attendance = (await db.execute(checked_in_stmt)).scalars().first()
    if attendance is None:
        latest_stmt = (
            select(EventAttendanceLog)
            .where(
                EventAttendanceLog.event_id == event_id,
                EventAttendanceLog.user_id == user_id,
                EventAttendanceLog.deleted_at.is_(None),
            )
            .order_by(EventAttendanceLog.checked_in_at.desc(), EventAttendanceLog.id.desc())
        )
        latest = (await db.execute(latest_stmt)).scalars().first()
        if latest and latest.checked_out_at is not None:
            # Idempotent submit: return the latest checkout result instead of hard-failing.
            return _checkout_response_from_attendance(latest, event_id=event_id)
        exc = HTTPException(status_code=404, detail={"code": "EVENT_CHECKIN_REQUIRED", "content": "체크인 완료 후 셀프 체크아웃을 제출할 수 있습니다."})
        _log_event_flow_http_exception(action="event_runtime_checkout_submit", event_id=event_id, user_id=user_id, exc=exc)
        raise exc

    uploaded_items: list[dict[str, Any]] = []
    committed = False
    try:
        uploaded_items = await _upload_checkout_image_files(filtered_files, user_id=user_id) if filtered_files else []

        # Policy: only the event proposer images are sent for post-use condition
        # analysis. APIND failure is recorded but never blocks manual review.
        condition_review: dict[str, Any] = {"status": "NOT_REQUESTED"}
        if is_event_proposer:
            condition_review = await analyze_space_condition_images(
                [_build_space_condition_review_url(str(item["key"])) for item in uploaded_items]
            )

        await db.execute(select(Event.id).where(Event.id == event_id).with_for_update())
        await db.refresh(attendance, with_for_update=True)
        if attendance.checked_out_at is not None:
            _cleanup_uploaded_checkout_items(uploaded_items)
            return _checkout_response_from_attendance(attendance, event_id=event_id)

        metadata = _attendance_metadata(attendance)
        metadata["checkout"] = {
            "checklist": request.checklist.model_dump(),
            "memo": request.memo,
            "images": uploaded_items,
            "submitted_by_user_id": user_id,
            "submitted_by_role": "EVENT_PROPOSER" if is_event_proposer else ("SPACE_PROVIDER" if require_operator else "PARTICIPANT"),
            "similarity": {
                "status": "SKIPPED",
                "reference_image_url": None,
                "rental_image_urls": [],
                "average_similarity": None,
                "similarities": [],
                "evidence_requested": False,
                "reason": "POST_USE_CONDITION_REVIEW_REPLACES_BASELINE_SIMILARITY",
                "checked_at": datetime.utcnow().isoformat(),
            },
            "condition_review": condition_review,
        }
        attendance.metadata_json = metadata
        attendance.status = "CHECKED_OUT"
        attendance.checked_out_at = datetime.utcnow()
        await enqueue_participant_checked_out_notification(
            db,
            event=event,
            checkout_user_id=user_id,
            attendance_log_id=int(attendance.id),
            checkout_source="HOST_MANUAL" if require_operator else "PARTICIPANT_MANUAL",
        )

        await db.commit()
        committed = True
        await db.refresh(attendance)
        return _checkout_response_from_attendance(attendance, event_id=event_id)
    except Exception:
        logger.exception(
            "[EVENT_FLOW_EXCEPTION] action=%s event_id=%s user_id=%s",
            "event_runtime_checkout_submit",
            event_id,
            user_id,
        )
        if not committed:
            _cleanup_uploaded_checkout_items(uploaded_items)
        raise


@router.post(
    "/{event_id}/runtime/checkout",
    response_model=EventRuntimeCheckoutResponse,
    description=(
        "[셀프 체크아웃 제출]\n"
        "- 호출 시점: 참여자가 체크아웃 화면에서 체크리스트/메모/전경 사진을 제출할 때\n"
        "- 요청 형식: multipart/form-data\n"
        "- data: EventRuntimeCheckoutSubmitRequest JSON 문자열\n"
        "- image_files: 체크아웃 사용 후 사진 파일 배열(최대 10장). 이벤트 제안자는 최소 2장 필요\n"
        "- 처리: 이벤트 제안자의 사진만 SLM 공간 상태 AI 검토에 전달\n"
        "- 비고: 기준 이미지 비교 및 AI 자동 승인/거절은 수행하지 않으며, 공간 제공자가 최종 판단합니다."
    ),
    openapi_extra={"summary": "셀프 체크아웃 제출", "x-summary-kr": "셀프 체크아웃 제출"},
)
async def submit_event_runtime_checkout(
    event_id: int,
    data: str = Form(..., description="EventRuntimeCheckoutSubmitRequest JSON 문자열"),
    image_files: list[UploadFile] | None = File(
        None,
        description="체크아웃 사용 후 사진 파일 배열(최대 10장). 이벤트 제안자는 최소 2장 제출해야 AI 검토가 진행됩니다.",
    ),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    return await _submit_event_runtime_checkout_core(
        db=db,
        event_id=event_id,
        user_id=user_id,
        data=data,
        image_files=image_files,
        require_operator=False,
    )


@router.post(
    "/{event_id}/runtime/checkout/host",
    response_model=EventRuntimeCheckoutResponse,
    description=(
        "[ProofPackage Host 제출(정책 2.2.5)]\n"
        "- 호출 시점: 이벤트 제안자/공간등록자가 Host 책임으로 체크아웃 증빙을 제출할 때\n"
        "- 요청 형식: multipart/form-data\n"
        "- data: EventRuntimeCheckoutSubmitRequest JSON 문자열\n"
        "- image_files: 체크아웃 사용 후 사진 파일 배열(최대 10장). 이벤트 제안자는 최소 2장 제출해야 AI 검토가 진행됩니다."
    ),
    openapi_extra={
        "summary": "Host 체크아웃 증빙 제출",
        "x-summary-kr": "Host 체크아웃 증빙 제출",
        "x-policy-section": "2.2.5",
    },
)
async def submit_event_runtime_checkout_by_host(
    event_id: int,
    data: str = Form(..., description="EventRuntimeCheckoutSubmitRequest JSON 문자열"),
    image_files: list[UploadFile] | None = File(
        None,
        description="체크아웃 사용 후 사진 파일 배열(최대 10장). 이벤트 제안자는 최소 2장 제출해야 AI 검토가 진행됩니다.",
    ),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    return await _submit_event_runtime_checkout_core(
        db=db,
        event_id=event_id,
        user_id=user_id,
        data=data,
        image_files=image_files,
        require_operator=True,
    )


async def _latest_completion_checkout_attendance(db: AsyncSession, *, event: Event) -> EventAttendanceLog | None:
    proposer_stmt = (
        select(EventAttendanceLog)
        .where(
            EventAttendanceLog.event_id == event.id,
            EventAttendanceLog.user_id == event.proposer_id,
            EventAttendanceLog.checked_out_at.is_not(None),
            EventAttendanceLog.deleted_at.is_(None),
        )
        .order_by(EventAttendanceLog.checked_out_at.desc(), EventAttendanceLog.id.desc())
    )
    attendance = (await db.execute(proposer_stmt)).scalars().first()
    if attendance is not None:
        return attendance

    latest_stmt = (
        select(EventAttendanceLog)
        .where(
            EventAttendanceLog.event_id == event.id,
            EventAttendanceLog.checked_out_at.is_not(None),
            EventAttendanceLog.deleted_at.is_(None),
        )
        .order_by(EventAttendanceLog.checked_out_at.desc(), EventAttendanceLog.id.desc())
    )
    return (await db.execute(latest_stmt)).scalars().first()


async def _mark_review_submission_as_checkout(
    db: AsyncSession,
    *,
    event: Event,
    review: EventReview,
) -> EventAttendanceLog | None:
    """Treat a post-event review as checkout evidence without overwriting manual checkout data."""
    if _event_response_lifecycle_status(event) != EVENT_LIFECYCLE_EVENT_COMPLETED:
        return None

    stmt_attendance = (
        select(EventAttendanceLog)
        .where(
            EventAttendanceLog.event_id == event.id,
            EventAttendanceLog.user_id == review.user_id,
            EventAttendanceLog.deleted_at.is_(None),
        )
        .order_by(EventAttendanceLog.checked_in_at.desc(), EventAttendanceLog.id.desc())
    )
    attendance = (await db.execute(stmt_attendance)).scalars().first()
    attendance_created = attendance is None
    if attendance is None:
        # Some completed events permit a review even when a QR check-in was not
        # recorded. Keep that distinction in metadata instead of fabricating a
        # QR check-in, while still leaving auditable completion evidence.
        attendance = EventAttendanceLog(
            event_id=int(event.id),
            user_id=int(review.user_id),
            source="REVIEW_SUBMISSION",
            status="CHECKED_OUT",
            checked_in_at=review.created_at or _now_utc_naive(),
            checked_out_at=_now_utc_naive(),
        )
        db.add(attendance)
    elif attendance.checked_out_at is not None or attendance.status == "CHECKED_OUT":
        return attendance

    metadata = _attendance_metadata(attendance)
    metadata["review_checkout"] = {
        "source": "REVIEW_SUBMISSION",
        "review_id": int(review.id),
        "review_submitted_at": (review.created_at or _now_utc_naive()).isoformat(),
        "attendance_record_created": attendance_created,
        "qr_checkin_recorded": not attendance_created,
    }
    # Completion-review clients use the checkout object. Keep a minimal,
    # explicit record here; review text and photos remain canonical on EventReview.
    metadata["checkout"] = {
        "checklist": {
            "cleanup_completed": False,
            "energy_safety_completed": False,
            "fixtures_facilities_ok": False,
            "security_closed": False,
            "community_issue_free": False,
        },
        "memo": "이벤트 종료 후 리뷰 제출로 자동 체크아웃 처리되었습니다.",
        "images": [],
        "submitted_by_user_id": int(review.user_id),
        "submitted_by_role": "EVENT_PROPOSER" if int(event.proposer_id or 0) == int(review.user_id) else "PARTICIPANT",
        "source": "REVIEW_SUBMISSION",
    }
    attendance.metadata_json = metadata
    attendance.status = "CHECKED_OUT"
    attendance.checked_out_at = attendance.checked_out_at or _now_utc_naive()
    await db.flush()
    return attendance


async def _recover_completion_checkout_from_reviews(
    db: AsyncSession,
    *,
    event: Event,
) -> EventAttendanceLog | None:
    """Repair legacy completed events that have reviews but no checkout package."""
    stmt_reviews = (
        select(EventReview)
        .where(EventReview.event_id == event.id, EventReview.deleted_at.is_(None))
        .order_by(
            case((EventReview.user_id == event.proposer_id, 0), else_=1),
            EventReview.created_at.desc(),
            EventReview.id.desc(),
        )
    )
    for review in (await db.execute(stmt_reviews)).scalars().all():
        attendance = await _mark_review_submission_as_checkout(db, event=event, review=review)
        if attendance is not None:
            return attendance
    return None


async def _completion_checkout_attendances(db: AsyncSession, *, event: Event) -> list[EventAttendanceLog]:
    """Return every submitted checkout package so completion review does not lose earlier evidence."""
    stmt = (
        select(EventAttendanceLog)
        .where(
            EventAttendanceLog.event_id == event.id,
            EventAttendanceLog.checked_out_at.is_not(None),
            EventAttendanceLog.deleted_at.is_(None),
        )
        .order_by(EventAttendanceLog.checked_out_at.desc(), EventAttendanceLog.id.desc())
    )
    return list((await db.execute(stmt)).scalars().all())


async def _build_event_completion_review_response(
    db: AsyncSession,
    *,
    event: Event,
    locale: str | None = None,
) -> EventCompletionReviewResponse:
    from app.models.operating_history import OperatingCase

    checkout_attendance = await _latest_completion_checkout_attendance(db, event=event)
    checkout_attendances = await _completion_checkout_attendances(db, event=event)

    stmt_reviews = (
        select(EventReview, User)
        .join(User, User.id == EventReview.user_id, isouter=True)
        .where(EventReview.event_id == event.id, EventReview.deleted_at.is_(None))
        .order_by(EventReview.created_at.desc(), EventReview.id.desc())
    )
    review_rows = list((await db.execute(stmt_reviews)).all())
    participant_review_rows, proposer_space_review_row = _split_review_rows_by_reviewer_role(event, review_rows)
    participant_reviews = [review for review, _user in participant_review_rows]

    checkout_response = (
        _completion_checkout_response_from_attendance(checkout_attendance, event_id=event.id)
        if checkout_attendance
        else None
    )
    checkout_submission_responses = [
        _completion_checkout_response_from_attendance(attendance, event_id=event.id)
        for attendance in checkout_attendances
    ]
    # The proposer has no mandatory checkout screen.  The post-use review photos
    # are the canonical AI input, but keep checkout.condition_review populated
    # for existing clients that already read that path on this screen.
    if proposer_space_review_row is not None:
        proposer_review, _proposer_review_user = proposer_space_review_row
        if proposer_review.space_condition_review is not None:
            proposer_condition_review = _space_condition_review_response(proposer_review.space_condition_review)
            if proposer_condition_review.status != "NOT_REQUESTED":
                if checkout_response is not None:
                    checkout_response.condition_review = proposer_condition_review
                for submission in checkout_submission_responses:
                    submission.condition_review = proposer_condition_review

    metadata = _attendance_metadata(checkout_attendance) if checkout_attendance is not None else {}
    operating_case = (await db.execute(select(OperatingCase).where(
        OperatingCase.event_id == event.id, OperatingCase.deleted_at.is_(None),
        OperatingCase.expires_at > operating_history.now(),
    ))).scalar_one_or_none()
    operating_facts = operating_case.facts if operating_case else {}
    proposer = getattr(event, "proposer", None)
    return EventCompletionReviewResponse(
        event_id=event.id,
        event=EventCompletionReviewEventInfo(
            event_id=event.id,
            title=event.title,
            purpose=event.purpose,
            activity_date=event.activity_date,
            activity_end_date=event.activity_end_date,
            start_time=event.start_time,
            end_time=event.end_time,
            activity_start_at=event.activity_start_at,
            activity_end_at=event.activity_end_at,
            schedule_label=_event_schedule_label(event),
            lifecycle_status=_event_response_lifecycle_status(event),
            expected_participants=int(event.expected_participants or 0),
            proposer_id=int(event.proposer_id),
            proposer_name=(proposer.nickname if proposer and proposer.nickname else None),
            space_id=event.space_id,
            space_name=event.space.name if event.space else None,
            space_address=event.space.address if event.space else None,
            thumbnail_url=_event_thumbnail_url(event),
        ),
        checkout=checkout_response,
        checkout_submissions=checkout_submission_responses,
        user_experience=_review_user_experience_summary(
            participant_reviews,
            average_stay_hours=_calc_duration_hours(event.start_time, event.end_time),
        ),
        recent_reviews=[_event_review_summary_item(review, user) for review, user in participant_review_rows],
        proposer_space_review=_completion_related_review_status(
            event,
            review_row=proposer_space_review_row,
            review_type=REVIEW_TYPE_SPACE,
            reviewer_user_id=int(event.proposer_id) if event.proposer_id is not None else None,
        ),
        decision_options=_completion_review_decision_options(locale),
        provider_review=_completion_review_record_from_metadata(metadata),
        operating_result_status=operating_facts.get("outcome", "NOT_RECORDED"),
        operating_result_revision=operating_case.revision if operating_case else 0,
        operating_result_required=not operating_case or operating_facts.get("outcome") == "INSUFFICIENT" or bool(operating_facts.get("needs_reconfirmation")),
        operating_result_endpoint=f"/api/events/{event.id}/operating-result",
    )


@router.get(
    "/{event_id}/completion-review",
    response_model=EventCompletionReviewResponse,
    description=(
        "[공간 사용 완료 및 확인 화면 조회]\n"
        "- 호출 시점: 공간 제공자가 이벤트 제안자 체크아웃 증빙/후기/참여자 반응을 확인하는 화면 진입 시\n"
        "- 권한: 이벤트 제안자 또는 공간 제공자 조회 가능\n"
        "- checkout: 제안자 체크아웃 증빙이 아직 없으면 null\n"
        "- user_experience/recent_reviews: 참여자가 작성한 EVENT_REVIEW만 집계\n"
        "- proposer_space_review: 이벤트 제안자가 작성하는 SPACE_REVIEW 상태와 호출 endpoint\n"
        "- provider_review: 공간 제공자가 이미 확인 결과를 제출했다면 반환\n"
        "- operating_result_*: 별도 실제 운영 결과의 저장 상태·입력 필요 여부·제공자 전용 경로. "
        "후기 또는 종료 확인만으로 사용 사례를 자동 확정하지 않습니다."
    ),
    openapi_extra={
        "summary": "공간 사용 완료 확인 화면 조회",
        "x-summary-kr": "공간 사용 완료 확인 화면 조회",
        "x-figma-screen": "공간 사용 완료 및 확인 REVIEW-01~04",
    },
)
async def get_event_completion_review(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    await _assert_event_runtime_operator(db, event_id=event_id, user_id=user_id)

    stmt_event = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(
            selectinload(Event.space).selectinload(Space.space_images),
            selectinload(Event.proposer),
        )
    )
    event = (await db.execute(stmt_event)).scalar_one_or_none()
    if event is None or event.space is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
    return await _build_event_completion_review_response(
        db,
        event=event,
        locale=_response_locale(locale, accept_language),
    )


@router.patch(
    "/{event_id}/completion-review",
    response_model=EventCompletionReviewResponse,
    description=(
        "[공간 사용 완료 확인 결과 제출]\n"
        "- 호출 시점: 공간 제공자가 REVIEW-02~04 화면의 '확인 완료하기' 버튼을 누를 때\n"
        "- 권한: 공간 제공자만 제출 가능. 내 장소에서 내가 연 이벤트는 동일 사용자이므로 가능\n"
        "- 저장 위치: 최신 체크아웃 로그 metadata_json.completion_review\n"
        "- 신규 결정값: APPROVED | REJECTED. AI 이미지 검토 결과는 참고용이며 자동 판단하지 않습니다."
    ),
    openapi_extra={
        "summary": "공간 사용 완료 확인 결과 제출",
        "x-summary-kr": "공간 사용 완료 확인 결과 제출",
        "x-figma-screen": "공간 사용 완료 및 확인 REVIEW-02~04",
    },
)
async def submit_event_completion_review(
    event_id: int,
    request: EventCompletionReviewSubmitRequest,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])

    stmt_event = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(
            selectinload(Event.space).selectinload(Space.space_images),
            selectinload(Event.proposer),
        )
    )
    event = (await db.execute(stmt_event)).scalar_one_or_none()
    if event is None or event.space is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
    if event.space.owner_id != f"u_{user_id}":
        raise HTTPException(
            status_code=403,
            detail={"code": "SPACE_COMPLETION_REVIEW_FORBIDDEN", "content": "공간 제공자만 공간 사용 완료 확인 결과를 제출할 수 있습니다."},
        )

    checkout_attendance = await _latest_completion_checkout_attendance(db, event=event)
    if checkout_attendance is None:
        checkout_attendance = await _recover_completion_checkout_from_reviews(db, event=event)
    if checkout_attendance is None:
        raise HTTPException(
            status_code=409,
            detail={"code": "CHECKOUT_EVIDENCE_NOT_FOUND", "content": "확인할 체크아웃 증빙이 아직 제출되지 않았습니다."},
        )

    metadata = _attendance_metadata(checkout_attendance)
    metadata["completion_review"] = {
        "decision": request.decision,
        "comment": request.comment,
        "reviewed_by_user_id": user_id,
        "reviewed_at": datetime.utcnow().isoformat(),
    }
    checkout_attendance.metadata_json = metadata
    if request.operating_result is not None:
        await operating_history.save_case(db, event, event.space, user_id, request.operating_result)
        _, rules = await operating_history.load_space(db, event.space_id)
        await operating_history.refresh_proposals(db, event.space, rules)
    await enqueue_space_usage_completion_review_result_notification(
        db,
        event=event,
        decision=request.decision,
        comment=request.comment,
        reviewer_user_id=user_id,
    )
    await db.commit()
    await db.refresh(checkout_attendance)
    return await _build_event_completion_review_response(
        db,
        event=event,
        locale=_response_locale(locale, accept_language),
    )


@router.get(
    "/{event_id}/runtime/issues",
    response_model=EventLiveIssueListResponse,
    description="[실시간 피드백 화면] 이벤트 진행 중 등록된 이슈 목록을 최신순으로 조회합니다.",
    openapi_extra={"summary": "실시간 이슈 목록 조회", "x-summary-kr": "실시간 이슈 목록 조회"},
)
async def list_event_live_issues(
    event_id: int,
    limit: int = Query(30, ge=1, le=100),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    await _assert_event_runtime_member(db, event_id=event_id, user_id=user_id)

    stmt = (
        select(EventLiveIssue, User)
        .join(User, User.id == EventLiveIssue.reporter_user_id)
        .where(
            EventLiveIssue.event_id == event_id,
            EventLiveIssue.deleted_at.is_(None),
            User.deleted_at.is_(None),
        )
        .order_by(EventLiveIssue.reported_at.desc(), EventLiveIssue.id.desc())
        .limit(limit)
    )
    result = await db.execute(stmt)
    rows = result.all()
    counts_stmt = (
        select(EventLiveIssue.status, func.count())
        .where(
            EventLiveIssue.event_id == event_id,
            EventLiveIssue.deleted_at.is_(None),
        )
        .group_by(EventLiveIssue.status)
    )
    counts_rows = (await db.execute(counts_stmt)).all()
    counts_map = {str(status): int(count) for status, count in counts_rows}
    items: list[EventLiveIssueItemResponse] = []
    for issue, user in rows:
        metadata = issue.metadata_json if isinstance(issue.metadata_json, dict) else {}
        category_code = _issue_effective_category_code(issue)
        items.append(
            EventLiveIssueItemResponse(
                issue_id=issue.id,
                category=_issue_category_label(category_code),
                category_code=category_code,
                title=_issue_display_title(issue),
                description=issue.description,
                status=issue.status,
                reporter_name=user.nickname or user.email,
                reported_at=issue.reported_at,
                is_urgent=bool(metadata.get("is_urgent", False)),
                status_label=_issue_status_label_and_theme(issue.status)[0],
                status_dot_color=_issue_status_dot_color(issue.status),
                action_note=metadata.get("action_note"),
                handled_by_user_id=metadata.get("handled_by_user_id") if isinstance(metadata.get("handled_by_user_id"), int) else None,
                handled_at=_parse_issue_metadata_datetime(metadata.get("handled_at")),
                resolution_result=metadata.get("resolution_result"),
                unresolvable_reason=metadata.get("unresolvable_reason"),
            )
        )
    return EventLiveIssueListResponse(
        items=items,
        total_count=len(items),
        new_count=counts_map.get("NEW", 0),
        in_progress_count=counts_map.get("IN_PROGRESS", 0),
        done_count=counts_map.get("RESOLVED", 0) + counts_map.get("UNRESOLVABLE", 0),
    )


@router.get(
    "/{event_id}/runtime/issues/form-meta",
    response_model=EventIssueFormMetaResponse,
    description="[불편사항 제출 화면] 카테고리/이벤트 요약 표시용 메타 정보를 조회합니다.",
    openapi_extra={"summary": "이슈 제출 화면 메타 조회", "x-summary-kr": "이슈 제출 화면 메타 조회"},
)
async def get_event_issue_form_meta(
    event_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    event = await _assert_event_runtime_member(db, event_id=event_id, user_id=user_id)
    time_label = ", ".join(event.time_slots or []) if event.time_slots else (
        f"{event.start_time or ''}~{event.end_time or ''}".strip("~") or None
    )
    return EventIssueFormMetaResponse(
        event_id=event.id,
        event_title=event.title,
        space_name=event.space.name,
        activity_date=event.activity_date,
        time_label=time_label,
        expected_participants=event.expected_participants,
    )


@router.post(
    "/{event_id}/runtime/issues",
    response_model=EventIssueCreateResponse,
    status_code=201,
    description="[불편사항 제출 화면] 이벤트 진행 중 이슈를 등록합니다.",
    openapi_extra={"summary": "실시간 이슈 등록", "x-summary-kr": "실시간 이슈 등록"},
)
async def create_event_live_issue(
    event_id: int,
    request: EventIssueCreateRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    event = await _assert_event_runtime_member(db, event_id=event_id, user_id=user_id)
    category_code = normalize_event_issue_category(request.category, title=request.title, description=request.description)

    issue = EventLiveIssue(
        event_id=event_id,
        reporter_user_id=user_id,
        category=category_code,
        title=request.title,
        description=request.description,
        status="NEW",
        reported_at=datetime.utcnow(),
    )
    db.add(issue)
    await db.flush()
    if int(event.proposer_id) != user_id:
        notification_payload = _issue_notification_payload(issue)
        issue_title = notification_payload["issue_title"]
        await enqueue_push_notification(
            db,
            user_id=int(event.proposer_id),
            notification_type=PushNotificationType.EVENT_ISSUE_UPDATED,
            category="issue_rule_adjustment",
            action_code="FEEDBACK_RECEIVED",
            title="새로운 피드백이 접수되었습니다",
            body=f"{issue_title} 관련 피드백이 접수되었습니다. 확인이 필요합니다.",
            target_endpoint=f"/api/events/{event_id}/runtime/issues/{issue.id}",
            target_method="GET",
            target_params={"event_id": event_id, "issue_id": issue.id},
            payload=notification_payload,
        )
    await db.commit()
    await db.refresh(issue)
    return EventIssueCreateResponse(
        issue_id=issue.id,
        event_id=event_id,
        status=issue.status,
        reported_at=issue.reported_at,
    )


@router.get(
    "/{event_id}/runtime/issues/{issue_id}",
    response_model=EventIssueDetailResponse,
    description=(
        "[운영자/참여자 공통 상세 화면 #3, #4, #5]\n"
        "- 호출 시점: 피드백 리스트 아이템 클릭 또는 푸쉬 알림 클릭 시\n"
        "- FE 용도: 이슈 본문, 진행 단계(접수/조치중/완료), 조치 내용, 처리자/처리시각, 평가 영역 표시\n"
        "- 참고: 제보자 화면에서는 can_evaluate=true 일 때만 평가 버튼/영역 활성화"
    ),
    openapi_extra={"summary": "실시간 이슈 상세 조회", "x-summary-kr": "실시간 이슈 상세 조회"},
)
async def get_event_live_issue_detail(
    event_id: int,
    issue_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _response_locale(locale, accept_language)
    user_id = int(user_data["user_id"])
    await _assert_event_runtime_member(db, event_id=event_id, user_id=user_id)

    stmt = (
        select(EventLiveIssue, User)
        .join(User, User.id == EventLiveIssue.reporter_user_id)
        .where(
            EventLiveIssue.id == issue_id,
            EventLiveIssue.event_id == event_id,
            EventLiveIssue.deleted_at.is_(None),
            User.deleted_at.is_(None),
        )
    )
    result = await db.execute(stmt)
    row = result.first()
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "ISSUE_NOT_FOUND", "content": "이슈를 찾을 수 없습니다."})
    issue, reporter = row

    metadata = dict(issue.metadata_json) if isinstance(issue.metadata_json, dict) else {}
    handled_by_user_id = metadata.get("handled_by_user_id")
    handled_by_name = None
    if isinstance(handled_by_user_id, int):
        handler_stmt = select(User).where(User.id == handled_by_user_id, User.deleted_at.is_(None))
        handler_result = await db.execute(handler_stmt)
        handler = handler_result.scalar_one_or_none()
        if handler:
            handled_by_name = handler.nickname or handler.email

    evaluations = metadata.get("evaluations", {})
    my_eval = evaluations.get(str(user_id), {}) if isinstance(evaluations, dict) else {}
    my_evaluation_submitted = bool(my_eval)

    status_label, status_theme = _issue_status_label_and_theme(issue.status, response_locale)
    handled_at_raw = metadata.get("handled_at")
    handled_at = None
    if isinstance(handled_at_raw, str):
        try:
            handled_at = datetime.fromisoformat(handled_at_raw)
        except ValueError:
            handled_at = None
    category_code = _issue_effective_category_code(issue)
    return EventIssueDetailResponse(
        issue_id=issue.id,
        event_id=issue.event_id,
        category=_issue_category_label(category_code, response_locale),
        category_code=category_code,
        title=_issue_display_title(issue),
        description=issue.description,
        status=issue.status,
        status_label=status_label,
        status_theme=status_theme,
        reporter_user_id=issue.reporter_user_id,
        reporter_name=reporter.nickname or reporter.email,
        reported_at=issue.reported_at,
        action_note=metadata.get("action_note"),
        handled_by_user_id=handled_by_user_id if isinstance(handled_by_user_id, int) else None,
        handled_by_name=handled_by_name,
        handled_at=handled_at,
        resolution_result=metadata.get("resolution_result"),
        unresolvable_reason=metadata.get("unresolvable_reason"),
        progress_steps=_issue_progress_steps(issue.status, response_locale),
        can_evaluate=(
            user_id == issue.reporter_user_id
            and issue.status in {"RESOLVED", "UNRESOLVABLE"}
            and not my_evaluation_submitted
        ),
        my_evaluation_submitted=my_evaluation_submitted,
        my_evaluation_result=my_eval.get("result"),
        my_evaluation_reasons=my_eval.get("reasons", []) if isinstance(my_eval.get("reasons", []), list) else [],
        my_evaluation_comment=my_eval.get("comment"),
    )


@router.patch(
    "/{event_id}/runtime/issues/{issue_id}/process",
    response_model=EventIssueProcessResponse,
    description=(
        "[운영자 처리 화면 #5]\n"
        "- 호출 시점 A: '조치 내용 전달하기' 버튼 클릭 시(action_note 전달)\n"
        "- 호출 시점 B: '처리 완료' 버튼 클릭 시(status 또는 resolution_result 전달)\n"
        "- 요청 규칙:\n"
        "  1) action_note만 전달하면 상태는 자동으로 IN_PROGRESS 전환\n"
        "  2) resolution_result=FULLY_RESOLVED|PARTIALLY_RESOLVED|UNRESOLVABLE 로 결과 제출 가능\n"
        "  3) 조치불가(UNRESOLVABLE)일 때 unresolvable_reason 필수\n"
        "  4) 이미 최종 처리(RESOLVED/UNRESOLVABLE)된 이슈는 재처리 불가\n"
        "- 처리 후: 제보자에게 EVENT_ISSUE_UPDATED 푸쉬 자동 생성"
    ),
    openapi_extra={"summary": "실시간 이슈 처리 상태 변경", "x-summary-kr": "실시간 이슈 처리 상태 변경"},
)
async def process_event_live_issue(
    event_id: int,
    issue_id: int,
    request: EventIssueProcessRequest,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    await _assert_event_runtime_operator(db, event_id=event_id, user_id=user_id)

    stmt_issue = select(EventLiveIssue).where(
        EventLiveIssue.id == issue_id,
        EventLiveIssue.event_id == event_id,
        EventLiveIssue.deleted_at.is_(None),
    )
    stmt_issue = stmt_issue.with_for_update().execution_options(populate_existing=True)
    issue_result = await db.execute(stmt_issue)
    issue = issue_result.scalar_one_or_none()
    if issue is None:
        raise HTTPException(status_code=404, detail={"code": "ISSUE_NOT_FOUND", "content": "이슈를 찾을 수 없습니다."})
    if issue.status in {"RESOLVED", "UNRESOLVABLE"}:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "ISSUE_ALREADY_FINALIZED",
                "content": _pick_locale_text(
                    _response_locale(locale, accept_language),
                    "이미 처리 완료된 이슈는 다시 진행할 수 없습니다.",
                    "This issue has already been completed and cannot be processed again.",
                ),
            },
        )

    if request.status is None and request.action_note is None and request.resolution_result is None and request.unresolvable_reason is None:
        raise HTTPException(status_code=400, detail={"code": "INVALID_REQUEST", "content": "변경할 필드를 하나 이상 전달해야 합니다."})

    now = datetime.utcnow()
    metadata = issue.metadata_json if isinstance(issue.metadata_json, dict) else {}

    if request.action_note is not None:
        metadata["action_note"] = request.action_note
        if request.status is None:
            issue.status = "IN_PROGRESS"

    target_status = request.status
    resolution_result = request.resolution_result
    if resolution_result == "FULLY_RESOLVED":
        target_status = "RESOLVED"
    elif resolution_result == "PARTIALLY_RESOLVED":
        target_status = "RESOLVED"
    elif resolution_result == "UNRESOLVABLE":
        target_status = "UNRESOLVABLE"

    if target_status == "UNRESOLVABLE" and not (request.unresolvable_reason and request.unresolvable_reason.strip()):
        raise HTTPException(status_code=400, detail={"code": "UNRESOLVABLE_REASON_REQUIRED", "content": "조치하지 못한 이유를 입력해야 합니다."})

    if target_status is not None:
        issue.status = target_status
        if target_status in {"RESOLVED", "UNRESOLVABLE"}:
            issue.resolved_at = now
        else:
            issue.resolved_at = None

    if resolution_result is not None:
        metadata["resolution_result"] = resolution_result
    if request.unresolvable_reason is not None:
        metadata["unresolvable_reason"] = request.unresolvable_reason

    metadata["handled_by_user_id"] = user_id
    metadata["handled_at"] = now.isoformat()
    issue.metadata_json = metadata
    flag_modified(issue, "metadata_json")

    if issue.reporter_user_id != user_id and issue.status in {"RESOLVED", "UNRESOLVABLE", "IN_PROGRESS"}:
        status_label, _ = _issue_status_label_and_theme(issue.status)
        notification_payload = _issue_notification_payload(issue)
        notification_payload["status_label"] = status_label
        issue_title = notification_payload["issue_title"]
        if issue.status == "UNRESOLVABLE":
            notification_title = "조치가 완료되지 않았습니다"
            notification_body = f"[{issue_title}] 조치가 어렵습니다. 상세 사유를 확인해 주세요."
        elif issue.status == "RESOLVED":
            notification_title = "조치가 완료되었습니다"
            notification_body = f"[{issue_title}] 조치가 완료되었습니다. 평가를 남겨주세요."
        else:
            notification_title = "실시간 피드백 상태가 업데이트되었습니다"
            notification_body = f"[{issue_title}] 상태가 '{status_label}'(으)로 변경되었습니다."

        await enqueue_push_notification(
            db,
            user_id=issue.reporter_user_id,
            notification_type=PushNotificationType.EVENT_ISSUE_UPDATED,
            category="issue_rule_adjustment",
            action_code=(
                "ISSUE_UNRESOLVABLE"
                if issue.status == "UNRESOLVABLE"
                else "ISSUE_RESOLVED"
                if issue.status == "RESOLVED"
                else "ISSUE_STATUS_UPDATED"
            ),
            title=notification_title,
            body=notification_body,
            target_endpoint=f"/api/events/{event_id}/runtime/issues/{issue.id}",
            target_method="GET",
            target_params={"event_id": event_id, "issue_id": issue.id},
            payload=notification_payload,
        )

    await db.commit()
    return EventIssueProcessResponse(
        issue_id=issue.id,
        event_id=event_id,
        status=issue.status,
        action_note=metadata.get("action_note"),
        resolution_result=metadata.get("resolution_result"),
        unresolvable_reason=metadata.get("unresolvable_reason"),
        handled_by_user_id=user_id,
        handled_at=now,
    )


@router.post(
    "/{event_id}/runtime/issues/{issue_id}/evaluation",
    response_model=EventIssueEvaluationResponse,
    description=(
        "[참여자 상세 화면: 조치 평가]\n"
        "- 호출 시점: 제보자가 '조치 평가하기' 버튼 클릭 시\n"
        "- FE 용도: 만족/개선필요 선택값과 불만족 사유(복수), 코멘트 저장\n"
        "- 제약: 제보자 본인만 가능, 이슈 상태가 RESOLVED 또는 UNRESOLVABLE 일 때만 가능, 1회만 제출 가능"
    ),
    openapi_extra={"summary": "실시간 이슈 조치 평가", "x-summary-kr": "실시간 이슈 조치 평가"},
)
async def evaluate_event_live_issue(
    event_id: int,
    issue_id: int,
    request: EventIssueEvaluationRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    event = await _assert_event_runtime_member(db, event_id=event_id, user_id=user_id)

    stmt_issue = select(EventLiveIssue).where(
        EventLiveIssue.id == issue_id,
        EventLiveIssue.event_id == event_id,
        EventLiveIssue.deleted_at.is_(None),
    )
    stmt_issue = stmt_issue.with_for_update().execution_options(populate_existing=True)
    issue_result = await db.execute(stmt_issue)
    issue = issue_result.scalar_one_or_none()
    if issue is None:
        raise HTTPException(status_code=404, detail={"code": "ISSUE_NOT_FOUND", "content": "이슈를 찾을 수 없습니다."})
    if issue.reporter_user_id != user_id:
        raise HTTPException(status_code=403, detail={"code": "ISSUE_FORBIDDEN", "content": "제보자만 조치 평가를 제출할 수 있습니다."})
    if issue.status not in {"RESOLVED", "UNRESOLVABLE"}:
        raise HTTPException(status_code=409, detail={"code": "ISSUE_NOT_FINALIZED", "content": "아직 평가 가능한 상태가 아닙니다."})

    if request.result == "SATISFIED" and request.reasons:
        raise HTTPException(status_code=400, detail={"code": "INVALID_EVALUATION", "content": "만족 평가에는 불만족 사유를 입력할 수 없습니다."})

    metadata = dict(issue.metadata_json) if isinstance(issue.metadata_json, dict) else {}
    evaluations = metadata.get("evaluations", {})
    if not isinstance(evaluations, dict):
        evaluations = {}
    if str(user_id) in evaluations:
        raise HTTPException(
            status_code=409,
            detail={"code": "ISSUE_EVALUATION_ALREADY_SUBMITTED", "content": "조치 평가는 1회만 제출할 수 있습니다."},
        )
    now = datetime.utcnow()
    evaluations[str(user_id)] = {
        "result": request.result,
        "reasons": request.reasons,
        "comment": request.comment,
        "evaluated_at": now.isoformat(),
    }
    metadata["evaluations"] = evaluations
    issue.metadata_json = metadata
    flag_modified(issue, "metadata_json")
    if int(event.proposer_id) != user_id:
        notification_payload = _issue_notification_payload(issue)
        notification_payload["evaluation_result"] = request.result
        issue_title = notification_payload["issue_title"]
        if request.result == "NEEDS_IMPROVEMENT":
            evaluation_body = f"{issue_title} 조치에 대해 추가 개선이 필요하다는 평가를 받았습니다."
        else:
            evaluation_body = f"{issue_title} 조치에 대해 만족 평가를 받았습니다."
        await enqueue_push_notification(
            db,
            user_id=int(event.proposer_id),
            notification_type=PushNotificationType.EVENT_ISSUE_UPDATED,
            category="issue_rule_adjustment",
            action_code="PARTICIPANT_EVALUATION_RECEIVED",
            title="참가자 평가가 도착했습니다",
            body=evaluation_body,
            target_endpoint=f"/api/events/{event_id}/runtime/issues/{issue.id}",
            target_method="GET",
            target_params={"event_id": event_id, "issue_id": issue.id},
            payload=notification_payload,
        )
    await db.commit()

    return EventIssueEvaluationResponse(
        issue_id=issue.id,
        event_id=event_id,
        result=request.result,
        reasons=request.reasons,
        comment=request.comment,
        evaluated_at=now,
    )


@router.post(
    "/{event_id}/participants",
    response_model=EventProposalResponse,
    status_code=201,
    description=(
        "[EVENT-D-01 / EVENT-A-01] 이벤트 참여 신청\n"
        "- 호출 시점: 참여 신청 화면에서 '신청하기' 버튼 클릭\n"
        "- FE 전달값: participant_count, participant_message, applicant_contact, agreed_rule_term_ids, agreed_event_policy\n"
        "- 제약: 참여 인원 1~2명 허용, 잔여 인원 초과 불가, 중복 참여 불가, 종료/취소/실패/만료 이벤트 참여 불가"
    ),
    openapi_extra={"summary": "이벤트 참여하기", "x-summary-kr": "이벤트 참여하기"},
)
async def join_event(
    event_id: int,
    request: EventParticipationApplyRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = user_data["user_id"]
    if request.agreed_event_policy is not True:
        raise HTTPException(
            status_code=400,
            detail={"code": "EVENT_POLICY_NOT_AGREED", "content": "이벤트 참여 규칙 및 취소 정책 동의가 필요합니다."},
        )
    requested_count = int(request.participant_count or 1)
    if requested_count < 1 or requested_count > 2:
        raise HTTPException(status_code=400, detail={"code": "PARTICIPANT_COUNT_INVALID", "content": "참여 인원은 1명 또는 2명만 선택할 수 있습니다."})
    async for session in get_async_db():
        await policy_lock(session)
        stmt_event = (
            select(Event)
            .where(Event.id == event_id, Event.deleted_at.is_(None))
            .options(selectinload(Event.space).selectinload(Space.space_rule_sets))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        res_event = await session.execute(stmt_event)
        event = res_event.scalar_one_or_none()
        if not event:
            raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없거나 삭제되었습니다."})
        await assert_transaction_allowed(session, event_id, int(user_id))
        _assert_event_joinable(event)
        await assert_new_reservation_allowed(session, event.space_id)

        stmt_participant = select(EventParticipant).where(
            EventParticipant.event_id == event_id,
            EventParticipant.user_id == user_id,
            EventParticipant.deleted_at.is_(None),
        ).order_by(EventParticipant.id.desc())
        res_participant = await session.execute(stmt_participant)
        existing_participant = res_participant.scalars().first()
        if existing_participant is not None and existing_participant.application_status != "CANCELLED":
            raise HTTPException(status_code=409, detail={"code": "ALREADY_PARTICIPANT", "content": "이미 해당 이벤트에 참여 중입니다."})

        participant_count_before_stmt = select(func.coalesce(func.sum(EventParticipant.participant_count), 0)).where(
            EventParticipant.event_id == event_id,
            EventParticipant.deleted_at.is_(None),
            EventParticipant.application_status != "CANCELLED",
        )
        participant_count_before = int((await session.execute(participant_count_before_stmt)).scalar() or 0)
        if isinstance(event.expected_participants, int) and event.expected_participants > 0:
            remaining_slots = max(0, int(event.expected_participants) - participant_count_before)
            if requested_count > remaining_slots:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "EVENT_PARTICIPANT_LIMIT_EXCEEDED",
                        "content": "남은 참여 가능 인원을 초과했습니다.",
                        "remaining_slots": remaining_slots,
                        "requested_count": requested_count,
                    },
                )

        applicant_snapshot = await booking_contact_snapshot(session, int(user_id))
        applicant_snapshot["user_id"] = int(user_id)
        applicant_snapshot["contact"] = applicant_snapshot["phone_number"]
        participant = existing_participant
        if participant is None:
            participant = EventParticipant(
                event_id=event_id,
                user_id=user_id,
            )
            session.add(participant)

        participant.participant_count = requested_count
        participant.participant_message = request.participant_message
        participant.agreed_rule_term_ids = [int(term_id) for term_id in (request.agreed_rule_term_ids or [])]
        participant.agreed_event_policy = True
        participant.application_status = "APPLIED"
        participant.applicant_contact_snapshot = applicant_snapshot
        await session.flush()

        participant_count_after_stmt = select(func.coalesce(func.sum(EventParticipant.participant_count), 0)).where(
            EventParticipant.event_id == event_id,
            EventParticipant.deleted_at.is_(None),
            EventParticipant.application_status != "CANCELLED",
        )
        participant_count_after = int((await session.execute(participant_count_after_stmt)).scalar() or 0)

        requester_name = str(user_data.get("nickname") or user_data.get("email") or f"유저#{user_id}")
        await enqueue_push_notification(
            session,
            user_id=int(user_id),
            notification_type=PushNotificationType.BOOKING_STATUS_CHANGED,
            category="normal",
            action_code="EVENT_APPLICATION_SUBMITTED",
            title="신청 완료 — 신청이 접수됐어요",
            body=f"{event.title} 참여 신청이 접수되었습니다.",
            target_endpoint="/api/events/me",
            target_method="GET",
            payload={"event_id": event.id, "participant_status": "RECEIVED"},
        )
        await _enqueue_event_entry_notice_if_needed(
            session,
            event=event,
            user_id=int(user_id),
        )
        if int(event.proposer_id) != int(user_id):
            await _enqueue_event_entry_notice_if_needed(
                session,
                event=event,
                user_id=int(event.proposer_id),
            )

        if int(event.proposer_id) != int(user_id):
            await enqueue_push_notification(
                session,
                user_id=int(event.proposer_id),
                notification_type=PushNotificationType.EVENT_REVIEW_REQUEST,
                category="normal",
                action_code="EVENT_APPLICATION_RECEIVED",
                title="신청 접수 — 새로운 참여 신청이 들어왔어요",
            body=f"{requester_name}님이 {event.title} 이벤트 참여를 {requested_count}명으로 신청했습니다.",
                target_endpoint=f"/api/events/{event.id}/runtime/host-dashboard",
                target_method="GET",
                target_params={"event_id": event.id},
                payload={"event_id": event.id, "applicant_user_id": int(user_id)},
            )

            if (
                isinstance(event.expected_participants, int)
                and event.expected_participants > 0
                and participant_count_before < event.expected_participants <= participant_count_after
            ):
                await enqueue_push_notification(
                    session,
                    user_id=int(event.proposer_id),
                    notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
                    category="normal",
                    action_code="EVENT_FULL",
                    title="이벤트 마감 — 정원이 모두 찼어요",
                    body=f"{event.title} 이벤트가 정원 {event.expected_participants}명으로 마감되었습니다.",
                    target_endpoint=f"/api/events/{event.id}/runtime/host-dashboard",
                    target_method="GET",
                    target_params={"event_id": event.id},
                    payload={
                        "event_id": event.id,
                        "participant_count": participant_count_after,
                        "expected_participants": event.expected_participants,
                    },
                )

        await evaluate_award_and_notify_badges(session, user_id, trigger="event_participation_join")
        await session.commit()
        await session.refresh(event)
        return _event_to_response(event)
    raise HTTPException(status_code=500, detail={"code": "JOIN_FAILED", "content": "참여 처리 중 오류가 발생했습니다."})


@router.post(
    "/{event_id}/participants/me/cancel",
    response_model=EventParticipationCancelResponse,
    description=(
        "[참여 취소] 로그인 사용자의 이벤트 참여 신청을 취소합니다. "
        "결제가 생성된 경우 응답의 payment_cancel_required/payment_cancel_endpoint를 보고 결제 취소/환불 플로우로 이어갑니다."
    ),
    openapi_extra={"summary": "내 이벤트 참여 취소", "x-summary-kr": "내 이벤트 참여 취소"},
)
async def cancel_my_event_participation(
    event_id: int,
    request: EventParticipationCancelRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    stmt = (
        select(EventParticipant)
        .where(
            EventParticipant.event_id == event_id,
            EventParticipant.user_id == user_id,
            EventParticipant.deleted_at.is_(None),
            EventParticipant.application_status != "CANCELLED",
        )
        .options(selectinload(EventParticipant.event), selectinload(EventParticipant.payment))
    )
    participant = (await db.execute(stmt)).scalar_one_or_none()
    if participant is None or participant.event is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_PARTICIPATION_NOT_FOUND", "content": "취소할 참여 신청을 찾을 수 없습니다."})
    if participant.event.lifecycle_status in {EVENT_LIFECYCLE_EVENT_COMPLETED, EVENT_LIFECYCLE_CANCELLED, EVENT_LIFECYCLE_REJECTED, EVENT_LIFECYCLE_FAILED}:
        raise HTTPException(status_code=409, detail={"code": "EVENT_PARTICIPATION_CANCEL_NOT_ALLOWED", "content": "현재 이벤트 상태에서는 참여를 취소할 수 없습니다."})

    now = datetime.utcnow()
    metadata = dict(participant.applicant_contact_snapshot) if isinstance(participant.applicant_contact_snapshot, dict) else {}
    metadata["cancel"] = {
        "cancelled_at": now.isoformat(),
        "cancel_reason": request.cancel_reason,
        "cancel_comment": request.cancel_comment,
    }
    participant.applicant_contact_snapshot = metadata
    participant.application_status = "CANCELLED"
    await _cancel_scheduled_event_entry_notice(
        db,
        event_id=event_id,
        user_id=user_id,
        cancelled_at=now,
    )

    payment = participant.payment

    if int(participant.event.proposer_id) != user_id:
        await enqueue_push_notification(
            db,
            user_id=int(participant.event.proposer_id),
            notification_type=PushNotificationType.EVENT_STATUS_CHANGED,
            category="normal",
            action_code="EVENT_PARTICIPATION_CANCELLED",
            title="참여 취소 — 참여자가 신청을 취소했어요",
            body=f"{participant.event.title} 참여 신청이 취소되었습니다.",
            target_endpoint=f"/api/events/{event_id}/runtime/host-dashboard",
            target_method="GET",
            target_params={"event_id": event_id, "participant_user_id": user_id},
            payload={
                "event_id": event_id,
                "participant_user_id": user_id,
                "action_code": "EVENT_PARTICIPATION_CANCELLED",
                "cancel_reason": request.cancel_reason,
            },
        )

    await db.commit()
    payment_cancel_required = bool(payment and payment.status in {"PAYMENT_CREATED", "COMPLETED"})
    return EventParticipationCancelResponse(
        event_id=event_id,
        participant_id=participant.id,
        application_status="CANCELLED",
        payment_id=payment.id if payment else None,
        payment_status=payment.status if payment else None,
        payment_cancel_required=payment_cancel_required,
        payment_cancel_endpoint=f"/api/payments/{payment.id}/cancel" if payment_cancel_required else None,
        cancelled_at=now,
    )


@router.get(
    "/{event_id}/participation",
    response_model=EventParticipationViewResponse,
    description=(
        "[EVENT-D-01 / EVENT-A-01 / EVENT-A-02] 이벤트 참여 신청 화면 조회\n"
        "- 호출 시점: 이벤트 상세에서 '참여 신청' 진입 시\n"
        "- FE 용도: 상단 이벤트 카드 + 신청자 기본정보 + 수칙 체크리스트 렌더링\n"
        "- 이벤트 제안자도 상세 확인 용도로 조회 가능하며, proposer.user_id로 등록자를 식별할 수 있음\n"
        "- 참고: applicant_contact는 기존 신청이 있으면 신청 시점 snapshot 값이 내려감"
    ),
    openapi_extra={"summary": "이벤트 참여 화면 데이터 조회", "x-summary-kr": "이벤트 참여 화면 데이터 조회"},
)
async def get_event_participation_view(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    response_locale = _response_locale(locale, accept_language)
    stmt = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(
            selectinload(Event.space).selectinload(Space.space_images),
            selectinload(Event.space).selectinload(Space.space_rule_sets),
            selectinload(Event.proposer).selectinload(User.user_profile),
            selectinload(Event.payments),
        )
    )
    event = (await db.execute(stmt)).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})

    participant_count_stmt = select(func.coalesce(func.sum(EventParticipant.participant_count), 0)).where(
        EventParticipant.event_id == event_id,
        EventParticipant.deleted_at.is_(None),
        EventParticipant.application_status != "CANCELLED",
    )
    current_participants = int((await db.execute(participant_count_stmt)).scalar() or 0)

    applicant_stmt = (
        select(User)
        .where(User.id == user_id, User.deleted_at.is_(None))
        .options(selectinload(User.user_profile))
    )
    applicant = (await db.execute(applicant_stmt)).scalar_one_or_none()
    applicant_profile = applicant.user_profile if applicant else None
    my_participant = (
        await db.execute(
            select(EventParticipant)
            .where(
                EventParticipant.event_id == event_id,
                EventParticipant.user_id == user_id,
                EventParticipant.deleted_at.is_(None),
                EventParticipant.application_status != "CANCELLED",
            )
            .order_by(EventParticipant.id.desc())
        )
    ).scalars().first()
    my_participant_snapshot = (
        my_participant.applicant_contact_snapshot
        if my_participant is not None and isinstance(my_participant.applicant_contact_snapshot, dict)
        else {}
    )

    deliberation = (
        await db.execute(
            select(EventDeliberation)
            .where(EventDeliberation.event_id == event.id, EventDeliberation.deleted_at.is_(None))
        )
    ).scalar_one_or_none()
    adjusted_event = _adjusted_event_values(event, deliberation)
    rules = await _load_event_participation_rules(
        db,
        event=event,
        deliberation=deliberation,
        adjusted_event=adjusted_event,
        locale=response_locale,
    )
    max_participants = int(adjusted_event.get("expected_participants") or event.expected_participants or 0)
    remaining_slots = max(0, max_participants - current_participants) if max_participants > 0 else 1
    max_participant_count = min(2, remaining_slots) if remaining_slots >= 1 else 0

    applicant_name = (
        str(my_participant_snapshot.get("real_name") or getattr(applicant, "real_name", None) or "").strip()
        or str(getattr(applicant_profile, "nickname", None) or "").strip()
        or str(getattr(applicant, "nickname", None) or "").strip()
        or str(getattr(applicant, "email", None) or user_data.get("email") or "").split("@")[0]
        or f"유저#{user_id}"
    )
    proposer = event.proposer
    proposer_profile = proposer.user_profile if proposer else None
    proposer_summary = None
    if proposer is not None:
        proposer_summary = EventProposerSummary(
            user_id=int(proposer.id),
            nickname=(
                str(getattr(proposer_profile, "nickname", None) or "").strip()
                or str(getattr(proposer, "nickname", None) or "").strip()
                or f"유저#{int(proposer.id)}"
            ),
            profile_image=(
                getattr(proposer_profile, "profile_image", None)
                or getattr(proposer, "profile_image", None)
            ),
            score=float(getattr(proposer, "score", 0.0) or 0.0),
            level=int(getattr(proposer, "level", 1) or 1),
            introduce=(
                getattr(proposer_profile, "brief_introduction", None)
                or getattr(proposer, "introduce", None)
            ),
        )
    return EventParticipationViewResponse(
        event_id=event.id,
        proposer=proposer_summary,
        title=adjusted_event.get("title") or event.title,
        activity_date=adjusted_event.get("activity_date") or event.activity_date,
        activity_end_date=adjusted_event.get("activity_end_date"),
        start_time=adjusted_event.get("start_time"),
        end_time=adjusted_event.get("end_time"),
        activity_start_at=event.activity_start_at,
        activity_end_at=event.activity_end_at,
        duration_hours=_calc_duration_hours(adjusted_event.get("start_time"), adjusted_event.get("end_time")),
        space_id=event.space_id,
        space_name=event.space.name if event.space else "",
        space_address=event.space.address if event.space else None,
        thumbnail_url=_event_thumbnail_url(event),
        current_participants=current_participants,
        max_participants=max_participants,
        remaining_slots=max(0, max_participants - current_participants),
        applicant_name=applicant_name,
        applicant_contact=(
            my_participant_snapshot.get("contact") if my_participant is not None else getattr(applicant, "phone_number", None)
        ),
        applicant_email=(
            my_participant_snapshot.get("email") if my_participant is not None
            else getattr(applicant, "email", None) or getattr(applicant, "contact_email", None)
        ),
        default_participant_count=1,
        min_participant_count=1,
        max_participant_count=max_participant_count,
        participant_message_max_length=500,
        participation_rules=rules,
        event_policy_agreement_label=str(_event_display_text("이벤트 참여 규칙 및 취소 정책에 동의합니다.", response_locale)),
        **event_link_pair(event.id),
    )


@router.get(
    "/{event_id}/participants",
    response_model=EventParticipantListResponse,
    description=(
        "[EVENT-HOST-01] 이벤트 참여 신청자 목록 조회\n"
        "- 이벤트 제안자만 조회할 수 있습니다.\n"
        "- 참여 신청 시 작성한 메시지와 신청 인원을 내려줍니다.\n"
        "- 이전 참여 신청의 직접 입력 연락처는 기존 응답에 유지됩니다."
    ),
    openapi_extra={"summary": "이벤트 참여 신청자 목록 조회", "x-summary-kr": "이벤트 참여 신청자 목록 조회"},
)
async def list_event_participants_for_proposer(
    event_id: int,
    include_cancelled: bool = Query(False, description="취소된 참여 신청까지 포함할지 여부"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    event = (
        await db.execute(select(Event).where(Event.id == event_id, Event.deleted_at.is_(None)))
    ).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
    if int(event.proposer_id) != user_id:
        raise HTTPException(status_code=403, detail={"code": "EVENT_PARTICIPANTS_FORBIDDEN", "content": "이벤트 제안자만 참여자 목록을 볼 수 있습니다."})

    conditions = [
        EventParticipant.event_id == event_id,
        EventParticipant.deleted_at.is_(None),
    ]
    if not include_cancelled:
        conditions.append(EventParticipant.application_status != "CANCELLED")
    result = await db.execute(
        select(EventParticipant)
        .where(*conditions)
        .options(selectinload(EventParticipant.user).selectinload(User.user_profile))
        .order_by(EventParticipant.created_at.asc(), EventParticipant.id.asc())
    )
    participants: list[EventParticipantApplicantResponse] = []
    total_participant_count = 0
    for participant in result.scalars().unique().all():
        snapshot = participant.applicant_contact_snapshot if isinstance(participant.applicant_contact_snapshot, dict) else {}
        user = participant.user
        profile = user.user_profile if user is not None else None
        participant_count = int(participant.participant_count or 1)
        total_participant_count += participant_count
        participants.append(
            EventParticipantApplicantResponse(
                participant_id=int(participant.id),
                user_id=int(participant.user_id),
                nickname=(
                    str(snapshot.get("nickname") or "").strip()
                    or str(getattr(profile, "nickname", None) or "").strip()
                    or str(getattr(user, "nickname", None) or "").strip()
                    or None
                ),
                applicant_contact=(
                    str(snapshot.get("phone_number") or "").strip()
                    or str(snapshot.get("contact") or "").strip()
                    or str(getattr(user, "phone_number", None) or "").strip()
                    or None
                ),
                applicant_email=(
                    str(snapshot.get("email") or "").strip()
                    or str(getattr(user, "email", None) or "").strip()
                    or str(getattr(user, "contact_email", None) or "").strip()
                    or None
                ),
                participant_count=participant_count,
                participant_message=participant.participant_message,
                application_status=participant.application_status,
                applied_at=participant.created_at,
                updated_at=participant.updated_at,
            )
        )
    return EventParticipantListResponse(
        event_id=event_id,
        total_count=len(participants),
        total_participant_count=total_participant_count,
        participants=participants,
    )


@router.patch(
    "/{event_id}",
    response_model=EventProposalResponse,
    description=(
        "이벤트 제안을 수정한 뒤 정책 체크와 리스크 계산을 다시 수행합니다.\n\n"
        "이 API는 작성 중 정보 수정/재진단 단계로 간주하므로 공간 등록자/피어에게 알림을 발송하지 않습니다. "
        "알림은 결제 진입, 경량 조정안 제출, 일반 숙의 생성 같은 최종 제출성 API에서만 발송합니다.\n\n"
        "상태 전이 규칙:\n"
        "- 정책 체크 기준: mismatch_count <=2 자동 허가, 3~5 경량 조정, 6+ 일반 숙의\n"
        "- 단, 운영 기간/운영 시간/최대 인원 조건을 벗어난 항목은 개수와 무관하게 최소 경량 조정으로 상향\n"
        "- 리스크 클래스 기준: Low/Medium은 정책 체크 라우팅을 유지, High는 일반 숙의로 상향\n"
        "- 최종 상태는 정책 체크 결과를 기본으로 하되 High Risk만 안전상 상향 적용"
    ),
    openapi_extra={"summary": "이벤트 제안 수정", "x-summary-kr": "이벤트 제안 수정"},
)
async def patch_event(
    event_id: int,
    request: EventProposalPatchRequest,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _response_locale(locale, accept_language)
    async for session in get_async_db():
        await policy_lock(session)
        stmt = (
            select(Event)
            .where(Event.id == event_id, Event.deleted_at.is_(None))
            .options(
                selectinload(Event.space).selectinload(Space.space_rule_sets),
                selectinload(Event.space).selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
                selectinload(Event.space).selectinload(Space.space_outcome_affordances).selectinload(SpaceOutcomeAffordance.outcome_affordance),
            )
        )
        result = await session.execute(stmt)
        event = result.scalar_one_or_none()
        if not event or not event.space:
            raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
        if event.proposer_id != user_data["user_id"]:
            raise HTTPException(status_code=403, detail={"code": "EVENT_FORBIDDEN", "content": "제안자만 이벤트를 수정할 수 있습니다."})

        previous_conditions = {**operating_history.event_conditions(event), "noise_level": event.noise_level,
            "participation_mode": event.participation_mode, "special_requests": event.special_requests}
        previous_space_id = event.space_id
        previous_rule_snapshot = deepcopy(event.submitted_rule_snapshot)
        previous_approval = deepcopy(event.approved_operation_conditions)
        target_space = event.space
        if request.space_id is not None and int(request.space_id) != int(event.space_id):
            space_stmt = (
                select(Space)
                .where(Space.id == request.space_id, Space.deleted_at.is_(None))
                .options(
                    selectinload(Space.space_rule_sets),
                    selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
                    selectinload(Space.space_outcome_affordances).selectinload(SpaceOutcomeAffordance.outcome_affordance),
                )
            )
            target_space = (await session.execute(space_stmt)).scalar_one_or_none()
            if target_space is None:
                raise HTTPException(status_code=404, detail={"code": "SPACE_NOT_FOUND", "content": "변경할 공간을 찾을 수 없습니다."})
            event.space_id = int(request.space_id)
            event.space = target_space
        await assert_transaction_allowed(session, int(event.id), int(user_data["user_id"]))
        await assert_relation_allowed(session, int(user_data["user_id"]), [int(target_space.owner_id[2:]) if str(target_space.owner_id).startswith("u_") else None])
        _apply_patch_to_event(event, request, locale=response_locale)
        changed_conditions = {**operating_history.event_conditions(event), "noise_level": event.noise_level,
            "participation_mode": event.participation_mode, "special_requests": event.special_requests}
        if request.resubmit_with_current_rules or previous_space_id != event.space_id or previous_conditions != changed_conditions:
            await assert_new_reservation_allowed(session, target_space.id)
            event.rule_submission_history = [*(event.rule_submission_history or []), {
                "space_id": previous_space_id, "rule_snapshot": previous_rule_snapshot,
                "requested_conditions": previous_conditions, "approved_conditions": previous_approval,
                "superseded_at": operating_history.iso(operating_history.now()), "resubmitted_by": int(user_data["user_id"]),
            }]
            event.submitted_rule_snapshot = None
            event.approved_operation_conditions = None
            await operating_history.freeze_submission(session, event, target_space)
        elif (request.model_fields_set - {"resubmit_with_current_rules"}).issubset({"title", "purpose"}):
            await session.commit()
            return _event_to_response(event)
        _raise_if_event_starts_in_past(event, locale=response_locale)
        if event.lifecycle_status in {EVENT_LIFECYCLE_PAYMENT_COMPLETED, EVENT_LIFECYCLE_EVENT_IN_PROGRESS}:
            raise HTTPException(
                status_code=409,
                detail={"code": "CONFIRMED_RESERVATION_SCHEDULE_LOCKED", "content": "결제 완료 또는 진행 중인 예약의 일정은 취소 후 다시 예약해야 합니다."},
            )
        if event.activity_start_at is None or event.activity_end_at is None:
            raise HTTPException(status_code=422, detail={"code": "EVENT_TIME_REQUIRED", "content": "예약 시작과 종료 시각이 필요합니다."})
        schedule_code = event_schedule_availability_code(target_space, event)
        if schedule_code == "SPACE_OUTSIDE_OPERATION_PERIOD":
            raise HTTPException(status_code=409, detail={"code": schedule_code, "content": "공간의 운영 기간 밖입니다."})
        conflict = None
        for start_at, end_at in event_booking_windows(event):
            conflict = await find_calendar_conflict(
                session, space_id=int(target_space.id), start_at=start_at, end_at=end_at, exclude_event_id=int(event.id)
            )
            if conflict is not None:
                break
        if conflict is not None:
            occupied_details = conflict_occupancy_details(conflict, space_zone(target_space))
            occupied_time_label = occupied_details["occupied_time_label"]
            raise HTTPException(
                status_code=409,
                detail={
                    "code": conflict.code,
                    "content": f"이미 점유된 시간입니다. ({occupied_time_label})" if occupied_time_label else "이미 점유된 시간입니다.",
                    **occupied_details,
                },
            )
        event_payload = _event_payload_from_request(request, event)
        body = risk_score_calculator.calculate_risk(event_payload, operating_history.frozen_policy_space(event, target_space))
        if isinstance(body, dict):
            event.risk_assess_result = body
        else:
            event.risk_assess_result = {"_request_status": -1, "_response": body} if body else {"_request_status": -1}
        _apply_policy_check(event, target_space, event_payload)
        _auto_approve_self_owned_light_deliberation_if_needed(event, target_space)
        deliberation_stmt = select(EventDeliberation).where(
            EventDeliberation.event_id == event.id,
            EventDeliberation.deleted_at.is_(None),
        )
        deliberation = (await session.execute(deliberation_stmt)).scalar_one_or_none()
        _sync_deliberation_with_event_patch(deliberation, event, target_space)
        await session.commit()
        await session.refresh(event)
        return _event_to_response(event)
    raise HTTPException(status_code=500, detail={"code": "EVENT_PATCH_FAILED", "content": "이벤트 수정 중 오류가 발생했습니다."})


@router.post(
    "/{event_id}/cancel",
    response_model=EventCancelResponse,
    description=(
        "[이벤트 취소] 이벤트 제안자가 본인 이벤트를 취소 상태로 전환합니다. "
        "결제 환불은 결제 취소 API(`/api/payments/{payment_id}/cancel-preview`, `/api/payments/{payment_id}/cancel`)로 별도 진행합니다. "
        "사용증명 발급 응답의 vcType이 있는 결제가 있으면 이벤트 취소 응답 후 비동기로 폐기 요청합니다."
    ),
    openapi_extra={"summary": "이벤트 취소", "x-summary-kr": "이벤트 취소"},
)
async def cancel_event(
    event_id: int,
    request: EventCancelRequest,
    background_tasks: BackgroundTasks,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    await policy_lock(db)
    stmt = select(Event).where(Event.id == event_id, Event.deleted_at.is_(None)).options(selectinload(Event.participants)).with_for_update()
    event = (await db.execute(stmt)).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
    if int(event.proposer_id) != user_id:
        raise HTTPException(status_code=403, detail={"code": "EVENT_CANCEL_FORBIDDEN", "content": "이벤트 제안자만 이벤트를 취소할 수 있습니다."})
    if event.lifecycle_status == EVENT_LIFECYCLE_CANCELLED or event.status == "cancelled":
        cancelled_at = event.updated_at or datetime.utcnow()
        event.lifecycle_status = EVENT_LIFECYCLE_CANCELLED
        event.status = "cancelled"
        await release_event_occupancy(db, event.id)
        await db.commit()
        return EventCancelResponse(
            event_id=event.id,
            lifecycle_status=EVENT_LIFECYCLE_CANCELLED,
            cancelled_participant_count=0,
            cancelled_at=cancelled_at,
        )
    if event.lifecycle_status in {EVENT_LIFECYCLE_EVENT_COMPLETED, EVENT_LIFECYCLE_CANCELLED, EVENT_LIFECYCLE_REJECTED, EVENT_LIFECYCLE_FAILED}:
        raise HTTPException(status_code=409, detail={"code": "EVENT_CANCEL_NOT_ALLOWED", "content": "현재 상태에서는 이벤트를 취소할 수 없습니다."})

    now = datetime.utcnow()
    event.lifecycle_status = EVENT_LIFECYCLE_CANCELLED
    event.status = "cancelled"
    await release_event_occupancy(db, event.id)
    await db.execute(
        update(EventDeliberation)
        .where(
            EventDeliberation.event_id == event.id,
            EventDeliberation.deleted_at.is_(None),
            EventDeliberation.status != "CANCELLED",
        )
        .values(status="CANCELLED", updated_at=now)
    )
    cancelled_participant_count = 0
    from app.services.event_cancellation_notice_service import notify_cancellation
    await notify_cancellation(db,event,actor_user_id=user_id,reason=request.cancel_comment or request.cancel_reason or "제안자 취소")
    for participant in event.participants or []:
        if participant.deleted_at is None and participant.application_status != "CANCELLED":
            participant.application_status = "CANCELLED"
            cancelled_participant_count += 1

    await cancel_scheduled_event_entry_notices(
        db,
        event_id=event.id,
        cancelled_at=now,
        reason="CANCELLED_EVENT",
    )
    background_tasks.add_task(revoke_usage_proofs_for_event, event.id, request.cancel_reason or "event_cancelled")

    await db.commit()
    return EventCancelResponse(
        event_id=event.id,
        lifecycle_status=EVENT_LIFECYCLE_CANCELLED,
        cancelled_participant_count=cancelled_participant_count,
        cancelled_at=now,
    )


@router.get(
    "/{event_id}/settlement",
    response_model=EventSettlementDetailResponse,
    description=(
        "[이벤트 제안자 정산 상세] 이벤트 제안자가 본인 이벤트의 예상 정산 상세를 조회합니다. "
        "별도 정산 테이블 없이 현재 DB의 events, spaces, users, event_payments 값을 조합해 반환합니다. "
        "접근 권한은 이벤트 제안자(events.proposer_id)에게만 허용됩니다. "
        "결제 레코드가 아직 없으면 정산 대상이 아니므로 SETTLEMENT_NOT_FOUND를 반환합니다."
    ),
    responses={
        200: {
            "description": "정산 상세 조회 성공",
            "content": {
                "application/json": {
                    "example": {
                        "event_id": 314,
                        "payment_id": 113,
                        "settlement_status": "PAYMENT_COMPLETED",
                        "estimated_settlement_amount": 27930,
                        "usage_fee": 30000,
                        "level_discount_amount": 600,
                        "settlement_scheduled_date": "2025-12-27",
                        "settlement_scheduled_label": "2025.12.27 (이용 후 2일)",
                        "event": {
                            "event_id": 314,
                            "title": "레시피 공유마켓",
                            "activity_date": "2025-12-25",
                            "activity_end_date": None,
                            "time_label": "19:00 - 23:00",
                            "duration_hours": 4,
                            "expected_participants": 12,
                            "space_id": 78,
                            "space_name": "배다리 공유주방",
                            "space_address": "인천 중구 배다리로 1",
                            "thumbnail_url": "https://...",
                        },
                        "user": {
                            "user_id": 20,
                            "nickname": "김위웨어",
                            "profile_image": None,
                            "level": 2,
                            "level_label": "Lv.2",
                            "completed_usage_count": 3,
                        },
                        "breakdown": {
                            "base_usage_fee": 30000,
                            "level_discount_rate": 2,
                            "level_discount_rate_ratio": 0.02,
                            "level_discount_rate_label": "2%",
                            "level_discount_amount": 600,
                            "risk_surcharge_amount": 0,
                            "community_operation_fee_amount": 0,
                            "expected_credit_amount": 0,
                            "deposit_amount": 0,
                            "settlement_amount": 27930,
                            "currency": "KRW",
                        },
                    }
                }
            },
        },
        403: {"description": "이벤트 제안자 권한 없음"},
        404: {"description": "이벤트 또는 정산 기준 결제 없음"},
    },
    openapi_extra={"summary": "이벤트 제안자 정산 상세 조회", "x-summary-kr": "이벤트 제안자 정산 상세 조회"},
)
async def get_event_settlement_detail(
    event_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    stmt_event = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(
            selectinload(Event.space).selectinload(Space.space_images),
            selectinload(Event.proposer),
        )
    )
    event_result = await db.execute(stmt_event)
    event = event_result.scalar_one_or_none()
    if event is None or event.space is None or event.proposer is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})

    if int(event.proposer_id) != user_id:
        raise HTTPException(status_code=403, detail={"code": "SETTLEMENT_FORBIDDEN", "content": "이벤트 제안자만 정산 상세를 조회할 수 있습니다."})

    stmt_payment = select(EventPayment).where(
        EventPayment.event_id == event.id,
        EventPayment.user_id == event.proposer_id,
        EventPayment.deleted_at.is_(None),
    )
    payment_result = await db.execute(stmt_payment)
    payment = payment_result.scalar_one_or_none()
    if payment is None:
        raise HTTPException(status_code=404, detail={"code": "SETTLEMENT_NOT_FOUND", "content": "아직 정산 기준 결제가 없습니다."})

    usage_count_stmt = select(func.count()).select_from(EventPayment).where(
        EventPayment.user_id == event.proposer_id,
        EventPayment.status == "COMPLETED",
        EventPayment.deleted_at.is_(None),
    )
    usage_count_result = await db.execute(usage_count_stmt)
    completed_usage_count = int(usage_count_result.scalar() or 0)

    duration_hours = estimate_event_duration_hours(event)
    if event.time_slots:
        time_label = ", ".join(str(slot) for slot in event.time_slots if slot) or None
    elif event.start_time or event.end_time:
        time_label = f"{event.start_time or ''} - {event.end_time or ''}".strip(" -") or None
    else:
        time_label = None

    scheduled_date = _settlement_scheduled_date(event)
    proposer = event.proposer
    level = proposer.level if proposer.level is not None else None
    thumbnail_url = _event_thumbnail_url(event)

    base_usage_fee = float(payment.base_amount or 0)
    level_discount_rate = float(payment.level_discount_rate or 0)
    level_discount_amount = float(payment.level_discount_amount or 0)
    settlement_amount = float(payment.final_amount or 0)

    return EventSettlementDetailResponse(
        event_id=event.id,
        payment_id=payment.id,
        settlement_status=_settlement_status(event, payment),
        estimated_settlement_amount=settlement_amount,
        usage_fee=base_usage_fee,
        level_discount_amount=level_discount_amount,
        settlement_scheduled_date=scheduled_date.isoformat() if scheduled_date else None,
        settlement_scheduled_label=_format_settlement_date_label(scheduled_date),
        event=EventSettlementEventSummary(
            event_id=event.id,
            title=event.title,
            activity_date=event.activity_date,
            activity_end_date=event.activity_end_date,
            activity_start_at=event.activity_start_at,
            activity_end_at=event.activity_end_at,
            time_label=time_label,
            duration_hours=duration_hours,
            expected_participants=int(event.expected_participants or 0),
            space_id=event.space.id,
            space_name=event.space.name,
            space_address=event.space.address,
            thumbnail_url=thumbnail_url,
        ),
        user=EventSettlementUserSummary(
            user_id=proposer.id,
            nickname=proposer.nickname,
            profile_image=proposer.profile_image,
            level=level,
            level_label=f"Lv.{level}" if level is not None else None,
            completed_usage_count=completed_usage_count,
        ),
        breakdown=EventSettlementBreakdown(
            base_usage_fee=base_usage_fee,
            level_discount_rate=level_discount_rate,
            level_discount_rate_ratio=round(level_discount_rate / 100, 6),
            level_discount_rate_label=f"{level_discount_rate:g}%",
            level_discount_amount=level_discount_amount,
            risk_surcharge_amount=float(payment.risk_surcharge_amount or 0),
            community_operation_fee_amount=float(payment.community_operation_fee_amount or 0),
            expected_credit_amount=float(payment.expected_credit_amount or 0),
            deposit_amount=float(payment.deposit_amount or 0),
            settlement_amount=settlement_amount,
            currency=payment.currency or "KRW",
        ),
    )


@router.get(
    "/{event_id}/proposal-check",
    response_model=EventProposalCheckResponse,
    description=(
        "[C18] 제안서 검토 결과 화면에서 사용하는 API.\n"
        "이벤트 제안 결과(정책 항목별 PASS/WARN/FAIL)를 조회합니다.\n"
        "조회 전용 API이므로 알림을 발송하지 않습니다.\n"
        "FE 렌더링 기준:\n"
        "1) `proposal_check_result.items`: WARN/FAIL 항목만 기본 화면에 렌더링하고, "
        "각 항목의 `violation_summary`를 상세 드로어에 사용합니다. PASS 항목은 표시하지 않습니다.\n"
        "PASS 개수(`matched_count`)도 화면에 표시하지 않습니다. WARN/FAIL이 없으면 확인이 필요한 항목이 없다는 안내를 표시합니다.\n"
        "드로어 매핑: 항목명=items[].title, 판정=violation_summary.status, 공간 기준값=space_rule.value, "
        "모임 신청값=event_value.value, 판정 사유=reason, 비교 결과=comparison, 조정 권장 내용=recommended_action.\n"
        "공간의 수치 규칙과 비교하지 않는 위험 검토 항목은 space_rule이 null일 수 있습니다. "
        "이전 기록에 근거가 저장되지 않은 경우에도 값은 null이며 FE에서 임의의 값이나 위반을 만들지 않습니다. "
        "판정 문구는 items[].status_label을 사용합니다. 간단·함께조정에서는 WARN·FAIL 모두 조정 필요로 표시하며, WARN을 무조건 규칙 위반이라고 표현하지 않습니다.\n"
        "2) `status`: 정책 체크 자체 판정(AUTO_PASS/LIGHT_DELIBERATION/GENERAL_DELIBERATION)\n"
        "3) `effective_event_status`: 실제 다음 단계 라우팅/버튼 활성화 기준(결제 가능 여부 포함)\n"
        "중요: `status=AUTO_PASS`이면 Low/Medium Risk까지는 결제 가능(`risk_completed`)이며, "
        "High Risk일 때만 `need_deliberation`으로 상향될 수 있습니다. "
        "FE는 최종 진행 분기에서 반드시 `effective_event_status`를 사용해야 합니다."
    ),
    responses={
        200: {
            "description": "제안서 정책 체크 결과",
            "content": {
                "application/json": {
                    "examples": {
                        "auto_pass_and_risk_completed": {
                            "summary": "자동 승인 + 결제 가능",
                            "value": {
                                "event_id": 101,
                                "status": "AUTO_PASS",
                                "effective_event_status": "risk_completed",
                                "mismatch_count": 1,
                                "proposal_check_result": {
                                    "mismatch_count": 1,
                                    "warn_count": 1,
                                    "fail_count": 0,
                                    "items": [],
                                    "review_result": {
                                        "status": "AUTO_PASS",
                                        "event_status": "risk_completed",
                                        "message": "문제 없음",
                                    },
                                },
                            },
                        },
                        "auto_pass_but_light_deliberation_required": {
                            "summary": "정책 체크는 AUTO_PASS지만 High Risk로 일반 숙의 상향",
                            "value": {
                                "event_id": 102,
                                "status": "AUTO_PASS",
                                "effective_event_status": "need_deliberation",
                                "mismatch_count": 2,
                                "proposal_check_result": {
                                    "mismatch_count": 2,
                                    "warn_count": 2,
                                    "fail_count": 0,
                                    "items": [],
                                    "review_result": {
                                        "status": "AUTO_PASS",
                                        "event_status": "risk_completed",
                                        "message": "문제 없음",
                                    },
                                },
                            },
                        },
                        "violation_drawer_capacity": {
                            "summary": "인원 초과 항목의 드로어 데이터",
                            "value": {
                                "event_id": 103,
                                "status": "LIGHT_DELIBERATION",
                                "effective_event_status": "light_deliberation_required",
                                "mismatch_count": 1,
                                "proposal_check_result": {
                                    "mismatch_count": 1,
                                    "warn_count": 0,
                                    "fail_count": 1,
                                    "items": [
                                        {
                                            "sequence": 4,
                                            "title": "최대 인원 수 (이벤트)",
                                            "status": "FAIL",
                                            "reason": "예상 인원이 공간 최대 수용 인원을 초과해 인원 조정이 필요합니다.",
                                            "violation_summary": {
                                                "status": "FAIL",
                                                "reason": "예상 인원이 공간 최대 수용 인원을 초과해 인원 조정이 필요합니다.",
                                                "space_rule": {"label": "공간 최대 수용 인원", "value": "20명"},
                                                "event_value": {"label": "모임 신청 인원", "value": "60명"},
                                                "comparison": "60명 > 20명",
                                                "recommended_action": "참여 인원을 20명 이하로 변경해 주세요.",
                                            },
                                        }
                                    ],
                                    "review_result": {
                                        "status": "LIGHT_DELIBERATION",
                                        "event_status": "light_deliberation_required",
                                        "message": "간단 조정 필요",
                                    },
                                },
                            },
                        },
                    }
                }
            },
        }
    },
    openapi_extra={
        "summary": "이벤트 제안 결과 조회",
        "x-summary-kr": "이벤트 제안 결과 조회",
        "x-fe-routing-note": "화면 텍스트/항목은 status+items 사용, 실제 분기(결제/숙의)는 effective_event_status 사용",
    },
)
async def get_event_proposal_check(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _response_locale(locale, accept_language)
    async for session in get_async_db():
        stmt = select(Event).where(Event.id == event_id, Event.deleted_at.is_(None))
        result = await session.execute(stmt)
        event = result.scalar_one_or_none()
        if not event:
            raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
        if event.proposer_id != user_data["user_id"]:
            raise HTTPException(status_code=403, detail={"code": "EVENT_FORBIDDEN", "content": "제안자만 제안 결과를 조회할 수 있습니다."})
        if not isinstance(event.proposal_check_result, dict):
            raise HTTPException(status_code=404, detail={"code": "PROPOSAL_CHECK_NOT_FOUND", "content": "저장된 제안 결과가 없습니다."})
        return EventProposalCheckResponse(
            event_id=event.id,
            status=event.proposal_check_status or "UNKNOWN",
            effective_event_status=_event_response_policy_status(event),
            mismatch_count=event.mismatch_count or 0,
            proposal_check_result=_localize_proposal_check_result(event.proposal_check_result, response_locale, event.status),
        )
    raise HTTPException(status_code=500, detail={"code": "PROPOSAL_CHECK_FETCH_FAILED", "content": "제안 결과 조회 중 오류가 발생했습니다."})


@router.get(
    "/{event_id}/risk-analysis-result",
    response_model=EventRiskAnalysisResultResponse,
    description=(
        "[화면ID: 리스크 분석 결과][화면명: 공간 이용 리스크 평가] "
        "숙의 완료 또는 자동 승인 후, 결제 진입 전 단계에서 사용하는 이벤트 기준 리스크 분석 결과 화면 조회 API입니다. "
        "payment_id 없이 event_id만으로 조회합니다.\n\n"
        "FE 라우팅 기준:\n"
        "1) 리스크 분석 결과 화면 이후 이동은 `next_step`을 우선 사용합니다.\n"
        "2) `next_step=PAYMENT`이면 `next_step_endpoint`로 결제 생성/진입을 진행합니다.\n"
        "   - 기존 결제 레코드가 있으면 `next_step_method=GET`, 없으면 `POST`입니다.\n"
        "   - 결제 완료(`lifecycle_status=PAYMENT_COMPLETED`) 이후에는 다시 결제로 안내하지 않습니다.\n"
        "3) `next_step=LIGHT_REVIEW`이면 일반 숙의 API를 호출하지 말고 `next_step_endpoint`의 경량 숙의 제안서 보기 화면으로 이동합니다.\n"
        "4) `next_step=GENERAL_DELIBERATION`일 때만 `POST /api/deliberations` 일반 숙의 생성을 호출합니다.\n"
        "5) `peer_endorsement_status`는 일반 숙의 피어 보증 상태 표시용입니다. 경량 숙의 여부 판단에 사용하지 않습니다."
    ),
    openapi_extra={
        "summary": "이벤트 기준 리스크 분석 결과 조회",
        "x-summary-kr": "이벤트 기준 리스크 분석 결과 조회",
        "x-fe-routing-note": "리스크 분석 결과 이후 화면 이동은 next_step/next_step_endpoint/next_step_method를 우선 사용한다. 기존 결제가 있으면 PAYMENT는 GET, 없으면 POST다. 결제 완료 후에는 PAYMENT를 내려주지 않는다.",
    },
)
async def get_event_risk_analysis_result(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _response_locale(locale, accept_language)
    stmt = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(
            selectinload(Event.space).selectinload(Space.space_images),
            selectinload(Event.deliberation),
            selectinload(Event.proposer),
        )
    )
    result = await db.execute(stmt)
    event = result.scalar_one_or_none()
    if not event or not event.space or not event.proposer:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
    if int(event.proposer_id) != int(user_data["user_id"]):
        raise HTTPException(status_code=403, detail={"code": "EVENT_FORBIDDEN", "content": "제안자만 리스크 분석 결과를 조회할 수 있습니다."})
    if not isinstance(event.risk_assess_result, dict):
        raise HTTPException(status_code=404, detail={"code": "RISK_ANALYSIS_RESULT_NOT_FOUND", "content": "저장된 리스크 분석 결과가 없습니다."})
    stmt_payment = select(EventPayment).where(
        EventPayment.event_id == event.id,
        EventPayment.user_id == user_data["user_id"],
        EventPayment.deleted_at.is_(None),
    )
    payment_result = await db.execute(stmt_payment)
    payment = payment_result.scalar_one_or_none()
    return _build_event_risk_analysis_result(event, event.proposer, payment_id=payment.id if payment else None, locale=response_locale)


@router.patch(
    "/{event_id}/risk-analysis-result",
    response_model=EventRiskAnalysisResultResponse,
    description=(
        "[화면ID: 리스크 분석 결과][화면명: 공간 이용 리스크 평가] "
        "결제 진입 전 화면에서 예방 크레딧 토글(Self-assessment, Peer 보증)을 event_id 기준으로 저장합니다."
    ),
    openapi_extra={"summary": "이벤트 기준 리스크 분석 결과 토글 저장", "x-summary-kr": "이벤트 기준 리스크 분석 결과 토글 저장"},
)
async def patch_event_risk_analysis_result(
    event_id: int,
    request: EventRiskAnalysisResultPatchRequest,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = _response_locale(locale, accept_language)
    stmt = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(
            selectinload(Event.space).selectinload(Space.space_images),
            selectinload(Event.deliberation),
            selectinload(Event.proposer),
        )
    )
    result = await db.execute(stmt)
    event = result.scalar_one_or_none()
    if not event or not event.space or not event.proposer:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
    if int(event.proposer_id) != int(user_data["user_id"]):
        raise HTTPException(status_code=403, detail={"code": "EVENT_FORBIDDEN", "content": "제안자만 리스크 분석 결과를 수정할 수 있습니다."})
    if not isinstance(event.risk_assess_result, dict):
        raise HTTPException(status_code=404, detail={"code": "RISK_ANALYSIS_RESULT_NOT_FOUND", "content": "저장된 리스크 분석 결과가 없습니다."})
    if request.self_assessment_credit_opt_in is None and request.peer_verification_credit_opt_in is None:
        raise HTTPException(status_code=422, detail={"code": "INVALID_REQUEST", "content": "변경할 토글 값을 하나 이상 전달해야 합니다."})

    _set_risk_analysis_credit_options(
        event,
        self_assessment_credit_opt_in=request.self_assessment_credit_opt_in,
        peer_verification_credit_opt_in=request.peer_verification_credit_opt_in,
    )
    await db.commit()
    await db.refresh(event)
    stmt_payment = select(EventPayment).where(
        EventPayment.event_id == event.id,
        EventPayment.user_id == user_data["user_id"],
        EventPayment.deleted_at.is_(None),
    )
    payment_result = await db.execute(stmt_payment)
    payment = payment_result.scalar_one_or_none()
    return _build_event_risk_analysis_result(event, event.proposer, payment_id=payment.id if payment else None, locale=response_locale)


@router.get(
    "/{event_id}/review-summary",
    response_model=EventReviewSummaryResponse,
    description=(
        "[화면명: 이벤트 상세페이지 - 이벤트 요약/이용자 경험] "
        "이벤트 상세 화면 하단의 이벤트 요약, 이용자 경험 평균 별점, 재방문/긍정 경험 비율, 평균 체류 시간, "
        "리뷰 키워드를 event_id 기준으로 조회합니다. "
        "`/api/spaces/{id}/profile-summary`는 공간 전체 프로필 집계용이고, 이 API는 특정 이벤트 1건의 리뷰 집계용입니다. "
        "리뷰가 아직 없어도 화면 표시가 가능하도록 기본 요약과 빈 집계값을 내려줍니다."
    ),
    openapi_extra={
        "summary": "이벤트 리뷰 요약 조회",
        "x-summary-kr": "이벤트 리뷰 요약 조회",
        "x-figma-screen": "이벤트 상세페이지 리뷰 요약 / 이용자 경험",
    },
)
async def get_event_review_summary(
    event_id: int,
    locale: str | None = Query(None, description="AI 요약 표시 언어. ko 또는 en. 미전달/ko는 한국어, en은 영어"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
):
    normalized_locale = normalize_locale(locale or accept_language)
    stmt_event = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(selectinload(Event.space).selectinload(Space.space_images))
    )
    event_result = await db.execute(stmt_event)
    event = event_result.scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})

    stmt_reviews = (
        select(EventReview, User)
        .join(User, User.id == EventReview.user_id, isouter=True)
        .where(EventReview.event_id == event_id, EventReview.deleted_at.is_(None))
        .order_by(EventReview.created_at.desc(), EventReview.id.desc())
    )
    review_rows = list((await db.execute(stmt_reviews)).all())
    participant_review_rows, _proposer_space_review_row = _split_review_rows_by_reviewer_role(event, review_rows)
    global_rows = list((await db.execute(stmt_reviews.execution_options(moderation_global_totals=True))).all())
    global_participant_rows, _ = _split_review_rows_by_reviewer_role(event, global_rows)
    participant_reviews = [review for review, _user in global_participant_rows]
    duration_hours = _calc_duration_hours(event.start_time, event.end_time)
    user_experience = _review_user_experience_summary(
        participant_reviews,
        average_stay_hours=duration_hours,
    )
    top_keywords = [] if suppress_personal_summary() else user_experience.tags
    if suppress_personal_summary(): user_experience.tags = []
    apind_summary_cache = (
        await db.execute(
            select(EventReviewSummaryCache).where(
                EventReviewSummaryCache.event_id == event_id,
                EventReviewSummaryCache.review_type == REVIEW_TYPE_EVENT,
                EventReviewSummaryCache.locale == normalized_locale,
                EventReviewSummaryCache.status == "SUCCESS",
                EventReviewSummaryCache.ai_summary.is_not(None),
                EventReviewSummaryCache.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    summary_source: Literal["server_rule", "apind"] = "server_rule"
    summary_text = _format_event_review_summary(
        event,
        review_count=user_experience.review_count,
        average_rating=user_experience.average_rating,
        top_keywords=top_keywords,
        locale=normalized_locale,
    )
    if apind_summary_cache is not None and apind_summary_cache.ai_summary and not suppress_personal_summary():
        summary_source = "apind"
        summary_text = apind_summary_cache.ai_summary

    return EventReviewSummaryResponse(
        event_id=event.id,
        event=EventReviewSummaryEventInfo(
            event_id=event.id,
            title=event.title,
            purpose=event.purpose,
            activity_date=event.activity_date,
            activity_end_date=event.activity_end_date,
            start_time=event.start_time,
            end_time=event.end_time,
            activity_start_at=event.activity_start_at,
            activity_end_at=event.activity_end_at,
            schedule_label=_event_schedule_label(event),
            duration_hours=duration_hours,
            space_id=event.space_id,
            space_name=event.space.name if event.space else None,
            space_address=event.space.address if event.space else None,
            thumbnail_url=_event_thumbnail_url(event),
        ),
        summary=summary_text,
        summary_source=summary_source,
        user_experience=user_experience,
        recent_reviews=[_event_review_summary_item(review, user) for review, user in participant_review_rows],
    )


async def _can_review_early_ended_event(db: AsyncSession, event: Event, user_id: int) -> bool:
    if getattr(event, "early_ended_at", None) is None:
        return True
    attendance_id = await db.scalar(select(EventAttendanceLog.id).where(
        EventAttendanceLog.event_id == event.id,
        EventAttendanceLog.user_id == user_id,
        EventAttendanceLog.deleted_at.is_(None),
        EventAttendanceLog.source != "REVIEW_SUBMISSION",
    ).limit(1))
    return attendance_id is not None


@router.get(
    "/{event_id}/review/status",
    response_model=EventReviewStatusResponse,
    description=(
        "[이벤트 종료 알림 클릭 전 확인] 현재 사용자가 해당 이벤트 리뷰를 이미 작성했는지 확인합니다.\n"
        "FE는 이벤트 종료 알림 클릭 시 이 API를 먼저 호출한 뒤 next_action 기준으로 리뷰 작성 페이지 또는 리뷰 결과/요약 페이지로 이동합니다."
    ),
    openapi_extra={
        "summary": "내 이벤트 리뷰 작성 상태 조회",
        "x-summary-kr": "내 이벤트 리뷰 작성 상태 조회",
        "x-client-scope": "FE",
        "x-screen-id": "Notification/EventCompletedReviewRouting",
    },
)
async def get_my_event_review_status(
    event_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])

    stmt_event = select(Event).where(Event.id == event_id, Event.deleted_at.is_(None))
    event_result = await db.execute(stmt_event)
    event = event_result.scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없거나 삭제되었습니다."})

    stmt_participant = select(EventParticipant.id).where(
        EventParticipant.event_id == event_id,
        EventParticipant.user_id == user_id,
        EventParticipant.deleted_at.is_(None),
        EventParticipant.application_status != "CANCELLED",
    )
    participant_result = await db.execute(stmt_participant)
    is_participant = participant_result.scalar_one_or_none() is not None
    is_proposer = int(event.proposer_id) == user_id
    is_participant_or_proposer = is_participant or is_proposer

    if not is_participant_or_proposer:
        raise HTTPException(
            status_code=403,
            detail={"code": "NOT_PARTICIPANT", "content": "해당 이벤트 참여자 또는 이벤트 제안자만 리뷰 상태를 조회할 수 있습니다."},
        )

    stmt_review = select(EventReview).where(
        EventReview.event_id == event_id,
        EventReview.user_id == user_id,
        EventReview.deleted_at.is_(None),
    )
    review_result = await db.execute(stmt_review.execution_options(moderation_own_original=True))
    review = review_result.scalar_one_or_none()
    review_submitted = review is not None
    can_edit_review = False
    review_edit_deadline_at = None
    if review is not None:
        can_edit_review, review_edit_deadline_at = _can_edit_event_review(event, review)

    lifecycle_status = _event_response_lifecycle_status(event)
    is_event_completed = lifecycle_status == EVENT_LIFECYCLE_EVENT_COMPLETED
    # A post-event review is valid checkout evidence. The review flow remains
    # available even when the user missed the separate runtime checkout screen.
    evidence_submission_required = False
    can_write_review = (
        is_event_completed and is_participant_or_proposer and not review_submitted
        and (is_proposer or await _can_review_early_ended_event(db, event, user_id))
    )

    next_action: Literal["WRITE_REVIEW", "VIEW_REVIEW_RESULT", "SUBMIT_EVIDENCE", "NONE"]
    next_endpoint: str | None
    next_method: Literal["GET", "POST"] | None
    if review_submitted:
        next_action = "VIEW_REVIEW_RESULT"
        next_endpoint = f"/api/events/{event_id}/review-summary"
        next_method = "GET"
    elif evidence_submission_required:
        next_action = "SUBMIT_EVIDENCE"
        next_endpoint = f"/api/events/{event_id}/runtime/checkout/host" if is_proposer else f"/api/events/{event_id}/runtime/checkout"
        next_method = "POST"
    elif can_write_review:
        next_action = "WRITE_REVIEW"
        next_endpoint = f"/api/events/{event_id}/review"
        next_method = "POST"
    else:
        next_action = "NONE"
        next_endpoint = None
        next_method = None

    return EventReviewStatusResponse(
        event_id=event_id,
        user_id=user_id,
        is_event_completed=is_event_completed,
        is_participant_or_proposer=is_participant_or_proposer,
        review_submitted=review_submitted,
        review_id=review.id if review else None,
        review_created_at=review.created_at.isoformat() if review and review.created_at else None,
        review_updated_at=review.updated_at.isoformat() if review and review.updated_at else None,
        can_edit_review=can_edit_review,
        review_edit_deadline_at=review_edit_deadline_at.isoformat() if review_edit_deadline_at else None,
        evidence_submission_required=evidence_submission_required,
        can_write_review=can_write_review,
        next_action=next_action,
        next_endpoint=next_endpoint,
        next_method=next_method,
        review_update_endpoint=f"/api/events/{event_id}/review" if can_edit_review else None,
    )


@router.post(
    "/{event_id}/review",
    response_model=EventReviewResponse,
    status_code=201,
    description=(
        "이벤트 참여자 또는 이벤트 제안자가 사후 리뷰를 등록합니다. "
        "일반숙의에서 제안자 옵션 선택이 완료된 이벤트는 제안자 공간 리뷰 작성 이후 피어 증빙 확인 알림을 발송합니다."
    ),
    openapi_extra={
        "summary": "이벤트 리뷰 등록",
        "x-summary-kr": "이벤트 리뷰 등록",
        "requestBody": {
            "content": {
                "application/json": {
                    "schema": EventReviewCreateRequest.model_json_schema(),
                },
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "data": {"type": "string", "description": "EventReviewCreateRequest JSON 문자열"},
                            "review_image_files": {
                                "type": "array",
                                "items": {"type": "string", "format": "binary"},
                                "description": "리뷰 사진 파일. 최대 5장",
                            },
                        },
                        "required": ["data"],
                    }
                },
            }
        },
    },
)
async def create_event_review(
    event_id: int,
    http_request: Request,
    locale: str | None = Query(None, description="SLM AI 요약 언어. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    response_locale = normalize_locale(locale or accept_language)
    user_id = user_data["user_id"]
    request, review_image_files = await _parse_event_review_request(http_request, EventReviewCreateRequest)
    uploaded_review_items: list[dict[str, Any]] = []
    space_suitability = _normalize_space_suitability(request.space_suitability)
    operation_adjustment_feedback = _normalize_operation_adjustment_feedback(request.operation_adjustment_feedback)

    if space_suitability not in ("good_fit", "average", "disappointing"):
        exc = HTTPException(
            status_code=422,
            detail={"code": "INVALID_SPACE_SUITABILITY", "content": "space_suitability는 good_fit, average, disappointing 중 하나여야 합니다."},
        )
        _log_event_flow_http_exception(action="event_review_create", event_id=event_id, user_id=user_id, exc=exc)
        raise exc
    if operation_adjustment_feedback is not None and operation_adjustment_feedback not in ("none", "needed", "strongly_needed"):
        exc = HTTPException(
            status_code=422,
            detail={"code": "INVALID_OPERATION_FEEDBACK", "content": "operation_adjustment_feedback는 none, needed, strongly_needed 중 하나여야 합니다."},
        )
        _log_event_flow_http_exception(action="event_review_create", event_id=event_id, user_id=user_id, exc=exc)
        raise exc
    try:
        uploaded_review_items = await _upload_review_image_files(review_image_files, int(user_id)) if review_image_files else []
        review_images = uploaded_review_items or _review_images_for_storage(request.review_images)
    except Exception:
        _cleanup_uploaded_review_items(uploaded_review_items)
        raise

    async for session in get_async_db():
        persisted = False
        try:
            stmt_event = (
                select(Event)
                .where(Event.id == event_id, Event.deleted_at.is_(None))
                .options(selectinload(Event.space))
            )
            res_e = await session.execute(stmt_event)
            event = res_e.scalar_one_or_none()
            if event is None:
                exc = HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없거나 삭제되었습니다."})
                _log_event_flow_http_exception(action="event_review_create", event_id=event_id, user_id=user_id, exc=exc)
                raise exc

            stmt_participant = select(EventParticipant).where(
                EventParticipant.event_id == event_id,
                EventParticipant.user_id == user_id,
                EventParticipant.deleted_at.is_(None),
                EventParticipant.application_status != "CANCELLED",
            )
            res_p = await session.execute(stmt_participant)
            is_participant = res_p.scalar_one_or_none() is not None
            is_proposer = int(event.proposer_id) == int(user_id)
            if not is_participant and not is_proposer:
                exc = HTTPException(status_code=403, detail={"code": "NOT_PARTICIPANT", "content": "해당 이벤트 참여자 또는 이벤트 제안자만 리뷰를 작성할 수 있습니다."})
                _log_event_flow_http_exception(action="event_review_create", event_id=event_id, user_id=user_id, exc=exc)
                raise exc

            if not is_proposer and not await _can_review_early_ended_event(session, event, int(user_id)):
                raise HTTPException(403, detail={"code": "EVENT_REVIEW_CHECKIN_REQUIRED", "content": "체크인한 참여자만 후기를 작성할 수 있습니다."})

            stmt_review = select(EventReview).where(EventReview.event_id == event_id, EventReview.user_id == user_id)
            res_r = await session.execute(stmt_review)
            if res_r.scalar_one_or_none() is not None:
                exc = HTTPException(status_code=409, detail={"code": "ALREADY_REVIEWED", "content": "이미 해당 이벤트에 리뷰를 작성하셨습니다."})
                _log_event_flow_http_exception(action="event_review_create", event_id=event_id, user_id=user_id, exc=exc)
                raise exc

            review = EventReview(
                event_id=event_id,
                user_id=user_id,
                overall_experience_rating=request.overall_experience_rating,
                space_suitability=space_suitability,
                atmosphere_keywords=request.atmosphere_keywords,
                one_line_comment=request.one_line_comment,
                space_rating=request.space_rating,
                content_rating=request.content_rating,
                operation_rating=request.operation_rating,
                food_rating=request.food_rating,
                additional_comments=request.additional_comments,
                operation_adjustment_feedback=operation_adjustment_feedback,
                final_open_comments=request.final_open_comments,
                review_images=review_images,
            )
            session.add(review)
            await session.flush()
            await _mark_review_submission_as_checkout(session, event=event, review=review)
            await _analyze_proposer_review_space_condition(event=event, review=review)
            try:
                await submit_review_to_apind_and_cache(session, event=event, review=review, locale=response_locale)
            except Exception:
                logger.exception("APIND review summary submit failed after review create: event_id=%s review_id=%s", event_id, review.id)
            await evaluate_award_and_notify_badges(session, user_id, trigger="event_review_submitted")
            try:
                await submit_rule_change_signal_for_event(session, event_id)
            except Exception:
                logger.exception("APIND rule-change signal submit failed after review: event_id=%s", event_id)
            deliberation_result = await session.execute(
                select(EventDeliberation)
                .where(EventDeliberation.event_id == event_id, EventDeliberation.deleted_at.is_(None))
                .options(selectinload(EventDeliberation.event))
            )
            deliberation = deliberation_result.scalar_one_or_none()
            if (
                deliberation is not None
                and deliberation.event is not None
                and (deliberation.event.proposal_check_status or "").upper() == "GENERAL_DELIBERATION"
            ):
                await enqueue_peer_evidence_review_requests_if_ready(
                    session,
                    deliberation=deliberation,
                    trigger="event_review_submitted",
                )
            await enqueue_space_usage_completed_review_notifications(
                session,
                event=event,
                review_user_id=int(user_id),
                review_id=int(review.id),
            )
            await session.commit()
            persisted = True
            await session.refresh(review)
            return _event_review_response(review, event=event)
        except Exception:
            if not persisted:
                _cleanup_uploaded_review_items(uploaded_review_items)
            raise
    logger.error(
        "[EVENT_FLOW_ERROR] action=%s event_id=%s user_id=%s status=%s code=%s content=%s",
        "event_review_create",
        event_id,
        user_id,
        500,
        "REVIEW_FAILED",
        "리뷰 등록 중 오류가 발생했습니다.",
    )
    raise HTTPException(status_code=500, detail={"code": "REVIEW_FAILED", "content": "리뷰 등록 중 오류가 발생했습니다."})


@router.patch(
    "/{event_id}/review",
    response_model=EventReviewResponse,
    description=(
        "이벤트 리뷰 작성자가 본인 리뷰를 수정합니다. 수정 가능 기간은 이벤트 종료 시각 기준 14일입니다. "
        "이벤트 종료 시각을 계산할 수 없는 과거 데이터는 리뷰 작성 시각 기준 14일로 판단합니다. "
        "일반숙의에서 제안자 옵션 선택이 완료된 이벤트는 제안자 공간 리뷰 작성 이후 피어 증빙 확인 알림을 발송합니다."
    ),
    openapi_extra={
        "summary": "이벤트 리뷰 수정",
        "x-summary-kr": "이벤트 리뷰 수정",
        "x-client-scope": "FE",
        "x-screen-id": "EventReview/Edit",
        "requestBody": {
            "content": {
                "application/json": {
                    "schema": EventReviewUpdateRequest.model_json_schema(),
                },
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "data": {"type": "string", "description": "EventReviewUpdateRequest JSON 문자열"},
                            "review_image_files": {
                                "type": "array",
                                "items": {"type": "string", "format": "binary"},
                                "description": "교체할 리뷰 사진 파일. 최대 5장",
                            },
                        },
                    }
                },
            }
        },
    },
)
async def update_event_review(
    event_id: int,
    http_request: Request,
    locale: str | None = Query(None, description="SLM AI 요약 언어. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    response_locale = normalize_locale(locale or accept_language)
    request, review_image_files = await _parse_event_review_request(http_request, EventReviewUpdateRequest)
    uploaded_review_items: list[dict[str, Any]] = []
    provided_fields = request.model_fields_set
    if not provided_fields and not review_image_files:
        raise HTTPException(
            status_code=422,
            detail={"code": "EMPTY_REVIEW_UPDATE", "content": "수정할 리뷰 항목을 하나 이상 전달해야 합니다."},
        )

    stmt_event = (
        select(Event)
        .where(Event.id == event_id, Event.deleted_at.is_(None))
        .options(selectinload(Event.space))
    )
    event_result = await db.execute(stmt_event)
    event = event_result.scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없거나 삭제되었습니다."})

    stmt_review = select(EventReview).where(
        EventReview.event_id == event_id,
        EventReview.user_id == user_id,
        EventReview.deleted_at.is_(None),
    )
    review_result = await db.execute(stmt_review)
    review = review_result.scalar_one_or_none()
    if review is None:
        raise HTTPException(status_code=404, detail={"code": "REVIEW_NOT_FOUND", "content": "수정할 리뷰를 찾을 수 없습니다."})

    completion_supplement_review: dict[str, Any] | None = None
    if event.proposer_id is not None and int(event.proposer_id) == int(user_id):
        checkout_attendance = await _latest_completion_checkout_attendance(db, event=event)
        if checkout_attendance is not None:
            checkout_metadata = _attendance_metadata(checkout_attendance)
            provider_review = checkout_metadata.get("completion_review")
            if isinstance(provider_review, dict):
                provider_decision = str(provider_review.get("decision") or "").strip().upper()
                if provider_decision in {"SUPPLEMENT_REQUIRED", "ADDITIONAL_REVIEW_REQUIRED"}:
                    completion_supplement_review = provider_review

    can_edit, edit_deadline = _can_edit_event_review(event, review)
    if not can_edit:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "REVIEW_EDIT_WINDOW_EXPIRED",
                "content": "리뷰 수정 가능 기간이 지났습니다.",
                "edit_deadline_at": edit_deadline.isoformat() if edit_deadline else None,
            },
        )

    if "overall_experience_rating" in provided_fields and request.overall_experience_rating is None:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_REVIEW_RATING", "content": "overall_experience_rating은 null로 수정할 수 없습니다."},
        )
    if "space_suitability" in provided_fields and request.space_suitability is None:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_SPACE_SUITABILITY", "content": "space_suitability는 null로 수정할 수 없습니다."},
        )

    if "space_suitability" in provided_fields:
        space_suitability = _normalize_space_suitability(request.space_suitability or "")
        if space_suitability not in ("good_fit", "average", "disappointing"):
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "INVALID_SPACE_SUITABILITY",
                    "content": "space_suitability는 good_fit, average, disappointing 중 하나여야 합니다.",
                },
            )
        review.space_suitability = space_suitability

    if "operation_adjustment_feedback" in provided_fields:
        operation_adjustment_feedback = _normalize_operation_adjustment_feedback(request.operation_adjustment_feedback)
        if operation_adjustment_feedback is not None and operation_adjustment_feedback not in ("none", "needed", "strongly_needed"):
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "INVALID_OPERATION_FEEDBACK",
                    "content": "operation_adjustment_feedback는 none, needed, strongly_needed 중 하나여야 합니다.",
                },
            )
        review.operation_adjustment_feedback = operation_adjustment_feedback

    simple_update_fields = (
        "overall_experience_rating",
        "atmosphere_keywords",
        "one_line_comment",
        "space_rating",
        "content_rating",
        "operation_rating",
        "food_rating",
        "additional_comments",
        "final_open_comments",
    )
    for field_name in simple_update_fields:
        if field_name in provided_fields:
            setattr(review, field_name, getattr(request, field_name))

    persisted = False
    try:
        uploaded_review_items = await _upload_review_image_files(review_image_files, int(user_id)) if review_image_files else []
        if uploaded_review_items:
            review.review_images = uploaded_review_items
        elif "review_images" in provided_fields:
            review.review_images = _review_images_for_storage(request.review_images)

        await db.flush()
        await _mark_review_submission_as_checkout(db, event=event, review=review)
        review_images_changed = bool(uploaded_review_items) or "review_images" in provided_fields
        if event.proposer_id is not None and int(event.proposer_id) == int(user_id) and (
            review_images_changed or review.space_condition_review is None
        ):
            await _analyze_proposer_review_space_condition(event=event, review=review)
        try:
            await submit_review_to_apind_and_cache(db, event=event, review=review, locale=response_locale)
        except Exception:
            logger.exception("APIND review summary submit failed after review update: event_id=%s review_id=%s", event_id, review.id)
        try:
            await submit_rule_change_signal_for_event(db, event_id)
        except Exception:
            logger.exception("APIND rule-change signal submit failed after review update: event_id=%s", event_id)
        deliberation_result = await db.execute(
            select(EventDeliberation)
            .where(EventDeliberation.event_id == event_id, EventDeliberation.deleted_at.is_(None))
            .options(selectinload(EventDeliberation.event))
        )
        deliberation = deliberation_result.scalar_one_or_none()
        if (
            deliberation is not None
            and deliberation.event is not None
            and (deliberation.event.proposal_check_status or "").upper() == "GENERAL_DELIBERATION"
        ):
            await enqueue_peer_evidence_review_requests_if_ready(
                db,
                deliberation=deliberation,
                trigger="event_review_updated",
            )
        if completion_supplement_review is not None:
            await enqueue_space_usage_completion_supplement_submitted_notification(
                db,
                event=event,
                review_user_id=user_id,
                review_id=int(review.id),
                supplement_decision=str(completion_supplement_review.get("decision") or "").strip().upper(),
                supplement_comment=completion_supplement_review.get("comment"),
            )
        await db.commit()
        persisted = True
        await db.refresh(review)
        return _event_review_response(review, event=event)
    except Exception:
        if not persisted:
            _cleanup_uploaded_review_items(uploaded_review_items)
        raise


@router.post(
    "",
    response_model=EventProposalResponse,
    description=(
        "[C18] 이벤트 제안 시작 API.\n"
        "이벤트를 제안하고 즉시 내부 정책 체크 + 내부 리스크 스코어 계산을 수행합니다.\n\n"
        "이 API는 Trust Check/진단 결과 생성을 위한 저장 단계로 간주하므로 공간 등록자/피어에게 알림을 발송하지 않습니다. "
        "알림은 결제 진입, 경량 조정안 제출, 일반 숙의 생성 같은 최종 제출성 API에서만 발송합니다.\n\n"
        "처리 순서:\n"
        "1) 이벤트 기본 정보 저장\n"
        "2) `risk_assess_result` 계산/저장\n"
        "3) 정책 체크 결과(`proposal_check_result`, `mismatch_count`) 저장\n"
        "4) 리스크 클래스(Low/Medium/High)와 정책 체크 결과를 합산해 최종 `status` 결정\n\n"
        "상태 전이 규칙:\n"
        "- 정책 체크 기준: mismatch_count <=2 자동 허가, 3~5 경량 조정, 6+ 일반 숙의\n"
        "- 단, 운영 기간/운영 시간/최대 인원 조건을 벗어난 항목은 개수와 무관하게 최소 경량 조정으로 상향\n"
        "- 리스크 클래스 기준: Low/Medium은 정책 체크 라우팅을 유지, High는 일반 숙의로 상향\n"
        "- 최종 상태는 정책 체크 결과를 기본으로 하되 High Risk만 안전상 상향 적용"
    ),
    openapi_extra={
        "summary": "이벤트 제안",
        "x-summary-kr": "이벤트 제안",
        "x-status-flow": {
            "decision_source": [
                "proposal_check_result.mismatch_count",
                "risk_assess_result.risk_class",
            ],
            "proposal_check_thresholds": {"auto_pass_max": 2, "light_deliberation_max": 5},
            "risk_class_thresholds": {"low": "0-40", "medium": "41-70", "high": "71-100"},
            "final_decision_rule": "두 기준 중 더 높은 위험 레벨을 최종 이벤트 상태로 사용",
            "event_status": {
                "risk_completed": "자동 허가",
                "light_deliberation_required": "경량 조정 필요",
                "need_deliberation": "일반 숙의 필요",
                "deliberation_requested": "숙의 제출 완료(별도 Deliberation API에서 변경)",
            },
            "event_lifecycle_status": {
                "PROPOSED": "제안 생성",
                "UNDER_REVIEW": "리스크/정책 검토 중",
                "LIGHT_DELIBERATION_REQUIRED": "경량 숙의 필요",
                "GENERAL_DELIBERATION_REQUIRED": "일반 숙의 필요",
                "DELIBERATION_IN_PROGRESS": "숙의 진행 중",
                "PAYMENT_PENDING": "승인 완료, 결제 대기",
                "PAYMENT_IN_PROGRESS": "결제 진행 중",
                "PAYMENT_COMPLETED": "결제 완료",
                "EXPIRED_UNPAID": "결제 미완료 만료",
                "EVENT_IN_PROGRESS": "이벤트 진행 중(시작 시간 자동 전환/체크인 발생)",
                "EVENT_COMPLETED": "이벤트 종료시각 이후 자동 완료",
                "CANCELLED": "취소됨",
                "REJECTED": "공간 제공자 최종 거절",
                "FAILED": "실패",
            },
        },
    },
)
async def propose_event(
    request: EventProposalRequest,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    try:
        proposer_id = user_data["user_id"]
        response_locale = _response_locale(locale, accept_language)
        async for session in get_async_db():
            await policy_lock(session)
            stmt_space = (
                select(Space)
                .where(Space.id == request.space_id, Space.deleted_at.is_(None))
                .options(
                    selectinload(Space.space_rule_sets),
                    selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
                    selectinload(Space.space_outcome_affordances).selectinload(SpaceOutcomeAffordance.outcome_affordance),
                )
            )
            res_space = await session.execute(stmt_space)
            space = res_space.scalar_one_or_none()
            await assert_new_reservation_allowed(session, request.space_id)
            if not space:
                raise HTTPException(status_code=404, detail={"code": "SPACE_NOT_FOUND", "content": "공간을 찾을 수 없거나 삭제되었습니다."})

            reservation_type = request.reservation_type
            generated_title = f"공간만 예약 · {request.activity_date} · 예약자 {proposer_id}"
            categories = list(request.categories or [])
            if reservation_type == "SPACE_ONLY" and request.purpose_detail:
                categories = [
                    f"OTHER: {request.purpose_detail}" if str(item).upper() == "OTHER" else item
                    for item in categories
                ]
            equipment_types = list(request.equipment_types or [])
            if reservation_type == "SPACE_ONLY" and request.equipment_detail:
                equipment_types.append(f"DETAIL: {request.equipment_detail}")
            await assert_no_sanction(session, int(user_data['user_id']))
            owner_user_id=int(space.owner_id[2:]) if str(space.owner_id).startswith('u_') else None
            await assert_counterparties_allowed(session,[owner_user_id] if owner_user_id!=int(user_data['user_id']) else [])
            await assert_relation_allowed(session, int(user_data['user_id']), [owner_user_id])
            event = Event(
                space_id=request.space_id,
                proposer_id=proposer_id,
                activity_date=request.activity_date,
                activity_end_date=request.activity_end_date,
                time_slots=request.time_slots,
                start_time=request.start_time,
                end_time=request.end_time,
                title=(request.title or generated_title).strip(),
                expected_participants=request.expected_participants,
                purpose=request.purpose,
                categories=categories,
                participation_mode=request.participation_mode,
                equipment_types=equipment_types,
                noise_level=request.noise_level,
                food_policy=request.food_policy,
                alcohol_policy=request.alcohol_policy,
                special_requests=request.special_requests,
                reservation_type=reservation_type,
            )
            from app.services.provider_management_service import pricing_snapshot, assert_paid_reservation_allowed
            event.reservation_pricing_snapshot = pricing_snapshot(space)
            await assert_paid_reservation_allowed(session, event, space)
            _apply_event_request_utc_window(event, request, locale=response_locale)
            _raise_if_event_starts_in_past(event, locale=response_locale)
            duplicate_event = await _find_recent_duplicate_event(session, event)
            if event.activity_start_at is None or event.activity_end_at is None:
                raise HTTPException(status_code=422, detail={"code": "EVENT_TIME_REQUIRED", "content": "예약 시작과 종료 시각이 필요합니다."})
            schedule_code = event_schedule_availability_code(space, event)
            if schedule_code == "SPACE_OUTSIDE_OPERATION_PERIOD":
                raise HTTPException(status_code=409, detail={"code": schedule_code, "content": "공간의 운영 기간 밖입니다."})
            existing_conflict = None
            for start_at, end_at in event_booking_windows(event):
                existing_conflict = await find_calendar_conflict(
                    session, space_id=int(space.id), start_at=start_at, end_at=end_at,
                    exclude_event_id=duplicate_event.id if duplicate_event is not None else None,
                )
                if existing_conflict is not None:
                    break
            if existing_conflict is not None:
                occupied_details = conflict_occupancy_details(existing_conflict, space_zone(space))
                occupied_time_label = occupied_details["occupied_time_label"]
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": existing_conflict.code,
                        "content": f"이미 점유된 시간입니다. ({occupied_time_label})" if occupied_time_label else "이미 점유된 시간입니다.",
                        **occupied_details,
                    },
                )
            if duplicate_event is not None:
                return _event_to_response(duplicate_event, viewer_user_id=int(proposer_id), is_viewer_operator=True)
            event.reservation_contact_snapshot = await booking_contact_snapshot(session, int(proposer_id))
            await operating_history.freeze_submission(session, event, space)
            # Validate the frozen policy projection before the proposal is persisted.
            frozen_policy = operating_history.frozen_policy_space(event, space)
            session.add(event)
            await session.commit()
            await session.refresh(event)

            event_payload = _event_payload_from_request(request)
            body = risk_score_calculator.calculate_risk(event_payload, frozen_policy)
            if isinstance(body, dict):
                event.risk_assess_result = body
            else:
                event.risk_assess_result = {"_request_status": -1, "_response": body} if body else {"_request_status": -1}

            _apply_policy_check(event, space, event_payload)
            _auto_approve_self_owned_light_deliberation_if_needed(event, space)
            await session.commit()
            await session.refresh(event)
            return _event_to_response(event)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("이벤트 제안 중 오류: %s", e)
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail={"code": "EVENT_PROPOSAL_FAILED", "content": "이벤트 제안 처리 중 오류가 발생했습니다."})


@router.post(
    "/space-only",
    response_model=EventProposalResponse,
    openapi_extra={
        "summary": "공간만 예약 생성",
        "x-summary-kr": "공간만 예약 생성",
        "description": "참여자 모집 없이 공간을 예약합니다. 기존 이벤트 승인·숙의·결제 흐름을 동일하게 사용하며, 공개 이벤트/검색에는 노출되지 않습니다.",
    },
)
async def propose_space_only_reservation(
    request: SpaceOnlyReservationRequest,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    request.title = None
    return await propose_event(
        request=request,
        locale=locale,
        accept_language=accept_language,
        user_data=user_data,
        db=db,
    )
