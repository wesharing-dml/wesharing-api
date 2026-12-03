from pydantic import ValidationError
from app.services.consent_policy_service import assert_signup_consents, require_contact_profile
from fastapi import APIRouter, Body, HTTPException, Depends, Header, UploadFile, File, Form, BackgroundTasks, Query, Response
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool
from app.services.request_diagnostics import measure
import logging
import secrets
import jwt
import calendar

import traceback
from urllib.parse import urlencode
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, or_, delete, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from datetime import datetime, timedelta
from typing import List
import json

from ..schemas.users import (
    ValidateVerificationCodeRequest,
    ValidateVerificationCodeResponse,
    GoogleLoginRequest,
    GoogleLoginResponse,
    AppleLoginRequest,
    AppleLoginResponse,
    KakaoLoginRequest,
    KakaoLoginResponse,
    NaverLoginRequest,
    NaverLoginResponse,
    SendVerificationEmailRequest,
    SendVerificationEmailResponse,
    UserStatus,
    UserProfileResponse,
    UserProfileUpdateRequest,
    UserProfileCreateRequest,
    UserProfileDetailResponse,
    LogoutRequest,
    LogoutResponse,
    TokenRefreshRequest,
    TokenRefreshResponse,
    UserRoleSummary,
    UserTalentResponse,
    UserTalentVerificationSummary,
    UserVerifiedTalentItem,
    UserTalentCreateRequest,
    UserTalentUpdateRequest,
    TalentResponse,
    ProfileBadgeItem,
    ProfileTagItem,
    ProfileTagOptionsResponse,
    UserFavoriteSpaceItem,
    UserMypageSummaryResponse,
)
from ..schemas.tokens import TokenResponse, TokenType, UserTokenListResponse
from ..models.users import User
from ..models.user_profiles import UserProfile
from ..models.user_push_tokens import UserPushToken
from ..models.user_talents import UserTalent
from ..models.talent_verifications import TalentVerificationRequest
from ..models.spaces import Space
from ..models.events import Event
from ..models.event_participants import EventParticipant
from ..models.peer_groups import PeerGroup
from ..models.peer_group_members import PeerGroupMember
from ..models.profile_tags import ProfileTag, PROFILE_TAG_CATEGORY_INTEREST_SPACES, PROFILE_TAG_CATEGORY_INTEREST_ACTIVITIES, PROFILE_TAG_CATEGORY_ROLE_PARTICIPATION
from ..models.talents import Talent
from ..models.tokens import Token
from ..models.badges import Badge, UserBadge
from ..config.db import get_async_db
from ..config.base_config import config
from ..config.brand import brand

from ..utils.email_util import EmailUtil
from ..services.did_business_service import issue_signup_membership_proof, revoke_signup_membership_proof, verify_signup_membership_proof
from ..services.google_oauth_service import (
    exchange_google_authorization_code,
    get_google_identity_from_access_token,
)
from ..services.apple_oauth_service import get_apple_identity_from_identity_token
from ..services.kakao_oauth_service import (
    KakaoOAuthError,
    KakaoOAuthIdentity,
    exchange_kakao_authorization_code,
    get_kakao_identity_from_access_token,
)
from ..services.naver_oauth_service import (
    exchange_naver_authorization_code,
    get_naver_identity_from_access_token,
)
from ..services.social_oauth import OAuthIdentity, OAuthProviderError
from ..services.deep_link_service import user_profile_link_pair
from ..services.token_service import get_user_token_summary, next_level_remaining_points
from ..utils.file_util import S3FileUtil
from ..utils.display_labels import ACTION_LABELS, ROLE_LABELS, display_label
from app.i18n.messages import normalize_locale, translate
from app.services.auth_session_service import auth_error, decode_access_header, decode_session_token, log_auth_event

logger = logging.getLogger(__name__)

ALLOWED_PROFILE_PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
ALLOWED_QUALIFICATION_TYPES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB

router = APIRouter(prefix="/users")

OAUTH_CALLBACK_PROVIDERS = {"kakao", "naver", "google"}

TALENT_VERIFICATION_TYPE_LABELS = {
    "OFFICIAL": "공식 검증자",
    "RELATION_BASED": "관계 기반 검증",
}
TALENT_VERIFICATION_STATUS_LABELS = {
    "REQUESTED": "검증 요청",
    "IN_REVIEW": "검토 중",
    "APPROVED": "검증 완료",
    "REJECTED": "검증 반려",
    "CANCELLED": "취소됨",
    "EXPIRED": "검증 만료",
}

# 상수 정의
VERIFICATION_CODE_LENGTH = 6
VERIFICATION_CODE_EXPIRY_MINUTES = 5
JWT_SECRET_KEY = config.JWT_SECRET_KEY


def _auth_locale(locale: str | None = None, accept_language: str | None = None) -> str:
    return normalize_locale(locale or accept_language)


@router.get(
    "/oauth/{provider}/callback",
    tags=["user"],
    openapi_extra={
        "summary": "OAuth provider callback handoff",
        "description": (
            "OAuth provider callback endpoint registered with the API load balancer. "
            "It forwards the one-time authorization code and state to the configured web callback; "
            "the web callback then calls the matching POST /api/users/oauth/{provider} endpoint."
        ),
    },
)
async def oauth_callback_handoff(
    provider: str,
    code: str | None = Query(None, description="OAuth authorization code"),
    state: str | None = Query(None, description="OAuth state"),
    error: str | None = Query(None, description="OAuth provider error"),
    error_description: str | None = Query(None, description="OAuth provider error description"),
):
    """Relay a provider callback to the configured FE without exposing provider tokens."""
    normalized_provider = provider.lower()
    if normalized_provider not in OAUTH_CALLBACK_PROVIDERS:
        raise HTTPException(status_code=404, detail="지원하지 않는 OAuth 제공자입니다.")

    if not config.OAUTH_FE_CALLBACK_BASE_URL:
        logger.error("OAuth callback handoff target is not configured provider=%s", normalized_provider)
        raise HTTPException(status_code=503, detail="OAuth callback configuration is not ready.")

    callback_params = {
        key: value
        for key, value in {
            "code": code,
            "state": state,
            "error": error,
            "error_description": error_description,
        }.items()
        if value is not None
    }
    callback_url = (
        f"{config.OAUTH_FE_CALLBACK_BASE_URL}/auth/{normalized_provider}/callback"
        f"?{urlencode(callback_params)}"
    )
    return RedirectResponse(url=callback_url, status_code=302)

PROFILE_TAG_LABEL_FALLBACKS = {
    PROFILE_TAG_CATEGORY_INTEREST_SPACES: {
        "rooftop": "옥상",
        "meeting_room": "회의실",
        "park": "공원",
        "indoor": "실내",
        "outdoor": "야외",
        "kitchen": "주방",
        "studio": "스튜디오",
        "classroom": "강의실",
        "office": "사무공간",
    },
    PROFILE_TAG_CATEGORY_INTEREST_ACTIVITIES: {
        "performance": "공연",
        "workshop": "워크샵",
        "party": "파티",
        "discussion": "토론",
        "market": "마켓",
        "meeting": "회의",
        "festival": "축제",
        "book_club": "독서모임",
        "yoga": "요가",
        "class": "클래스",
        "lecture": "강연",
        "exhibition": "전시",
        "care": "돌봄",
        "networking": "네트워킹",
    },
    PROFILE_TAG_CATEGORY_ROLE_PARTICIPATION: {
        "owner": "공간 관리자",
        "space_owner": "공간 관리자",
        "proposer": "이벤트 제안자",
        "event_host": "이벤트 제안자",
        "peer": "피어",
        "peer_member": "피어",
        "participant": "참여자",
        "member": "참여자",
    },
}

PROFILE_TAG_EN_LABELS = {
    "공유 오피스": "Shared office",
    "스튜디오": "Studio",
    "갤러리": "Gallery",
    "카페/라운지": "Cafe/lounge",
    "세미나실": "Seminar room",
    "공방": "Workshop space",
    "공연": "Performance",
    "워크샵": "Workshop",
    "파티": "Party",
    "토론": "Discussion",
    "마켓": "Market",
    "회의": "Meeting",
    "축제": "Festival",
    "독서모임": "Book club",
    "기획자": "Planner",
    "운영자": "Operator",
    "참여자": "Participant",
    "후원자": "Sponsor",
    "멘토": "Mentor",
    "공간 관리자": "Space manager",
    "이벤트 제안자": "Event proposer",
    "피어": "Peer",
}


def _profile_tag_display_label(label: str, locale: str | None = None) -> str:
    if normalize_locale(locale) != "en":
        return label
    return PROFILE_TAG_EN_LABELS.get(label, label)


def generate_verification_code() -> str:
    """사용자가 입력하기 쉬운 6자리 숫자 인증 코드 생성."""
    return f"{secrets.randbelow(10 ** VERIFICATION_CODE_LENGTH):0{VERIFICATION_CODE_LENGTH}d}"


def _is_auth_code_bypass_email(email: str) -> bool:
    """테스트 계정 인증코드 우회 조건 (AUTH_CODE_BYPASS_ENABLED=true 인 환경에서만)."""
    if not config.AUTH_CODE_BYPASS_ENABLED:
        return False
    prefix = brand.TEST_EMAIL_PREFIX
    return bool(prefix and email.startswith(prefix)) or email.endswith("@test.com")


def _is_stage_app_review_login(email: str) -> bool:
    review_email = config.APP_REVIEW_LOGIN_EMAIL
    return bool(review_email) and config.ENV_PROFILE.lower() == "stage" and email.strip().lower() == review_email


def generate_jwt_token(user_id: int, email: str, auth_type: str = "access", *, expires_at: datetime | None = None) -> str:
    """JWT 토큰 생성 (추후 DID로 대체 예정)"""
    payload = {"user_id": user_id, "email": email, "exp": datetime.utcnow() + timedelta(days=30), "iat": datetime.utcnow()}
    if auth_type == "refresh":
        payload = {"user_id": user_id, "exp": datetime.utcnow() + timedelta(days=60), "iat": datetime.utcnow()}
    if expires_at is not None:
        payload["exp"] = expires_at

    encoded_jwt = jwt.encode({"iss": "PTC", **payload, "aud": "PTC", "auth_type": auth_type}, JWT_SECRET_KEY, algorithm="HS256")
    log_auth_event("token_issued", user_id=user_id, token_kind=auth_type,
                   expires_at=calendar.timegm(payload["exp"].utctimetuple()))
    return encoded_jwt


def _is_did_verification_timeout(result: dict | None) -> bool:
    """Return True for Authledger timeout/transport failures, not proof failures."""
    if not isinstance(result, dict):
        return False

    status_code = result.get("status_code")
    if status_code in {-1, 408, 504}:
        return True

    response_body = result.get("response_body")
    if isinstance(response_body, dict):
        code = str(response_body.get("code") or response_body.get("resultCode") or "").upper()
        raw = str(response_body.get("raw") or "").upper()
        message = str(response_body.get("message") or response_body.get("resultMessage") or "").upper()
        if code in {"DID_TIMEOUT", "TIMEOUT", "GATEWAY_TIMEOUT"}:
            return True
        if "TIMEOUT" in raw or "TIMEOUT" in message:
            return True

    code = str(result.get("code") or "").upper()
    message = str(result.get("message") or "").upper()
    return code == "DID_TIMEOUT" or "TIMEOUT" in message


async def _validate_active_user_signup_proof(user: User) -> tuple[str | None, str | None]:
    """Apply the existing ACTIVE-user DID check for every login provider."""
    if user.status != UserStatus.ACTIVE:
        return None, None

    if config.DID_OUTAGE_BYPASS_ENABLED:
        logger.info("DID_OUTAGE_BYPASS operation=signup_verify user_id=%s", user.id)
        return None, "DID_OUTAGE_BYPASSED"

    if not user.did_id or not user.did_signup_vc_type:
        logger.warning(
            "ACTIVE 사용자 가입증명 상태 미완료 user_id=%s did_exists=%s vc_type_exists=%s",
            user.id,
            bool(user.did_id),
            bool(user.did_signup_vc_type),
        )
        return "DID_SIGNUP_PROOF_NOT_READY", None

    did_verify = await verify_signup_membership_proof(user.id, timeout=config.DID_SIGNIN_VERIFICATION_TIMEOUT_SEC)
    if did_verify.get("success") is True:
        return None, None

    if config.DID_ALLOW_SIGNIN_ON_VERIFICATION_TIMEOUT and _is_did_verification_timeout(did_verify):
        logger.warning(
            "가입증명 검증 upstream timeout -> 로그인 허용 user_id=%s result=%s",
            user.id,
            did_verify,
        )
        return None, "DID_VERIFICATION_TIMEOUT_BYPASSED"

    logger.warning("가입증명 검증 실패로 로그인 차단 user_id=%s result=%s", user.id, did_verify)
    return "DID_SIGNUP_PROOF_VERIFICATION_FAILED", None


def _integrity_constraint_name(exc: IntegrityError) -> str:
    """Extract only a safe identifier, never exception text or bound values."""
    cause = exc.orig
    seen = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        name = getattr(cause, "constraint_name", None) or getattr(getattr(cause, "diag", None), "constraint_name", None)
        if isinstance(name, str) and 0 < len(name) <= 63 and name.isascii() and (name[0].isalpha() or name[0] == "_"):
            if all(character.isalnum() or character == "_" for character in name):
                return name
        cause = getattr(cause, "__cause__", None)
    return "unknown"


async def _find_or_create_kakao_user(session: AsyncSession, identity: KakaoOAuthIdentity) -> tuple[User, bool]:
    from app.services.user_identity_service import find_or_create_oauth_user
    try:
        return await find_or_create_oauth_user(session, identity, provider="kakao", account_id_field="kakao_account_id")
    except OAuthProviderError as exc:
        raise KakaoOAuthError(exc.code, exc.message, status_code=exc.status_code) from None


async def _find_or_create_oauth_user(session: AsyncSession, identity: OAuthIdentity, *, provider: str, account_id_field: str) -> tuple[User, bool]:
    from app.services.user_identity_service import find_or_create_oauth_user
    return await find_or_create_oauth_user(session, identity, provider=provider, account_id_field=account_id_field)


def get_user_from_token(authorization: str = Header(None)) -> dict:
    """JWT 토큰에서 사용자 정보 추출"""
    payload = decode_access_header(authorization, JWT_SECRET_KEY)
    return {"user_id": payload["user_id"], "email": payload.get("email")}


def get_user_from_token_optional(authorization: str = Header(None)) -> dict | None:
    """JWT 토큰이 있으면 사용자 정보 반환, 없거나 유효하지 않으면 None (401 미발생)."""
    try:
        return get_user_from_token(authorization)
    except HTTPException:
        return None


async def _build_user_role_summary(session: AsyncSession, user_id: int) -> UserRoleSummary:
    owned_space_count = int(
        (
            await session.execute(
                select(func.count(Space.id)).where(
                    Space.owner_id == f"u_{user_id}",
                    Space.deleted_at.is_(None),
                )
            )
        ).scalar()
        or 0
    )
    hosted_event_count = int(
        (
            await session.execute(
                select(func.count(Event.id)).where(
                    Event.proposer_id == user_id,
                    Event.reservation_type == "MEETING",
                    Event.deleted_at.is_(None),
                )
            )
        ).scalar()
        or 0
    )
    created_peer_group_count = int(
        (
            await session.execute(
                select(func.count(PeerGroup.id)).where(
                    PeerGroup.created_by_user_id == user_id,
                    PeerGroup.deleted_at.is_(None),
                    PeerGroup.status == "ACTIVE",
                )
            )
        ).scalar()
        or 0
    )
    joined_peer_group_count = int(
        (
            await session.execute(
                select(func.count(PeerGroupMember.id)).where(
                    PeerGroupMember.user_id == user_id,
                    PeerGroupMember.deleted_at.is_(None),
                    PeerGroupMember.status == "ACTIVE",
                )
            )
        ).scalar()
        or 0
    )
    peer_group_admin_count = int(
        (
            await session.execute(
                select(func.count(PeerGroupMember.id)).where(
                    PeerGroupMember.user_id == user_id,
                    PeerGroupMember.deleted_at.is_(None),
                    PeerGroupMember.status == "ACTIVE",
                    PeerGroupMember.role.in_(["ADMIN", "LEADER"]),
                )
            )
        ).scalar()
        or 0
    )

    active_role_codes: list[str] = []
    if owned_space_count > 0:
        active_role_codes.append("space_manager")
    if hosted_event_count > 0:
        active_role_codes.append("event_host")
    if created_peer_group_count > 0:
        active_role_codes.append("peer_group_creator")
    if peer_group_admin_count > 0:
        active_role_codes.append("peer_group_admin")
    if joined_peer_group_count > 0:
        active_role_codes.append("peer_group_member")

    if peer_group_admin_count > 0 or owned_space_count > 0:
        access_tier = "TIER_3"
        access_tier_label = "공동 운영"
        allowed_action_codes = [
            "event_propose",
            "event_join",
            "issue_report",
            "peer_opinion_submit",
            "evidence_submit",
            "light_review_feedback",
            "peer_group_manage",
            "rule_review_decide",
            "event_runtime_operate",
        ]
    elif joined_peer_group_count > 0 or hosted_event_count > 0:
        access_tier = "TIER_2"
        access_tier_label = "협력 참여"
        allowed_action_codes = [
            "event_propose",
            "event_join",
            "issue_report",
            "peer_opinion_submit",
            "evidence_submit",
            "light_review_feedback",
        ]
    else:
        access_tier = "TIER_1"
        access_tier_label = "기본 참여"
        allowed_action_codes = [
            "event_propose",
            "event_join",
            "issue_report",
        ]

    active_roles = [str(display_label(code, ROLE_LABELS)) for code in active_role_codes]
    allowed_actions = [str(display_label(code, ACTION_LABELS)) for code in allowed_action_codes]

    return UserRoleSummary(
        is_space_manager=owned_space_count > 0,
        is_event_host=hosted_event_count > 0,
        is_peer_group_creator=created_peer_group_count > 0,
        is_peer_group_admin=peer_group_admin_count > 0,
        is_peer_group_member=joined_peer_group_count > 0,
        owned_space_count=owned_space_count,
        hosted_event_count=hosted_event_count,
        created_peer_group_count=created_peer_group_count,
        joined_peer_group_count=joined_peer_group_count,
        active_role_codes=active_role_codes,
        active_roles=active_roles,
        access_tier=access_tier,
        access_tier_label=access_tier_label,
        allowed_action_codes=allowed_action_codes,
        allowed_actions=allowed_actions,
    )


def _profile_tag_text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


async def _profile_tag_labels(session: AsyncSession, category: str, values: list | None, locale: str | None = None) -> list[str]:
    """프로필 저장 원본값을 FE 표시용 한글 라벨로 변환한다."""
    if not values:
        return []

    label_map: dict[str, str] = dict(PROFILE_TAG_LABEL_FALLBACKS.get(category, {}))
    stmt = select(ProfileTag).where(ProfileTag.category == category, ProfileTag.deleted_at.is_(None))
    rows = (await session.execute(stmt)).scalars().all()
    for row in rows:
        label = str(row.label or "").strip()
        if not label:
            continue
        label_map[str(row.id)] = label
        label_map[label] = label

    labels: list[str] = []
    for raw in values:
        text = _profile_tag_text(raw)
        if text is None:
            continue
        labels.append(_profile_tag_display_label(label_map.get(text, text), locale))
    return labels


def _public_space_image_url(space: Space) -> str | None:
    images = getattr(space, "space_images", None) or []
    for image in images:
        if image.deleted_at is not None or not image.key:
            continue
        return S3FileUtil().public_file_url(str(image.key))
    return None


async def _build_profile_badges(session: AsyncSession, user_id: int) -> list[ProfileBadgeItem]:
    stmt = (
        select(UserBadge, Badge)
        .join(Badge, UserBadge.badge_id == Badge.id)
        .where(
            UserBadge.user_id == user_id,
            UserBadge.deleted_at.is_(None),
            UserBadge.status == "EARNED",
            UserBadge.is_visible_on_profile.is_(True),
            Badge.deleted_at.is_(None),
            Badge.is_active.is_(True),
        )
        .order_by(UserBadge.earned_at.desc().nullslast(), UserBadge.created_at.desc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        ProfileBadgeItem(
            user_badge_id=user_badge.id,
            badge_id=badge.id,
            badge_code=badge.code,
            badge_name=badge.badge_name,
            category=badge.category,
            image=badge.image,
            earned_at=user_badge.earned_at.isoformat() if user_badge.earned_at else (user_badge.created_at.isoformat() if user_badge.created_at else None),
        )
        for user_badge, badge in rows
    ]


def _talent_response(talent: Talent) -> TalentResponse:
    return TalentResponse(
        id=talent.id,
        custom_id=talent.custom_id,
        talent_type=talent.talent_type,
        category_name=talent.category_name,
        name=talent.name,
        surface_tags=talent.surface_tags,
        essence_tags=talent.essence_tags,
        notes=talent.notes,
    )


def _talent_verification_summary(request: TalentVerificationRequest | None) -> UserTalentVerificationSummary | None:
    if request is None:
        return None
    is_verified = request.status == "APPROVED"
    return UserTalentVerificationSummary(
        verification_request_id=int(request.id),
        verification_type=request.verification_type,
        verification_type_label=TALENT_VERIFICATION_TYPE_LABELS.get(request.verification_type, request.verification_type),
        status=request.status,
        status_label=TALENT_VERIFICATION_STATUS_LABELS.get(request.status, request.status),
        verified_at=request.decided_at if is_verified else None,
        display_on_profile=is_verified,
    )


def _normalize_talent_name(value: str | None) -> str:
    return "".join(str(value or "").lower().split())


async def _latest_talent_verification_map(
    session: AsyncSession,
    *,
    user_id: int,
    user_talents: list[UserTalent],
) -> dict[int, TalentVerificationRequest]:
    if not user_talents:
        return {}

    stmt = (
        select(TalentVerificationRequest)
        .where(
            TalentVerificationRequest.requester_user_id == user_id,
            TalentVerificationRequest.deleted_at.is_(None),
        )
        .order_by(TalentVerificationRequest.created_at.desc(), TalentVerificationRequest.id.desc())
    )
    rows = list((await session.execute(stmt)).scalars().all())
    by_user_talent: dict[int, TalentVerificationRequest] = {}
    by_talent: dict[int, TalentVerificationRequest] = {}
    by_name: dict[str, TalentVerificationRequest] = {}
    for row in rows:
        if row.user_talent_id is not None and int(row.user_talent_id) not in by_user_talent:
            by_user_talent[int(row.user_talent_id)] = row
        if row.talent_id is not None and int(row.talent_id) not in by_talent:
            by_talent[int(row.talent_id)] = row
        name_key = _normalize_talent_name(row.talent_name)
        if name_key and name_key not in by_name:
            by_name[name_key] = row

    result: dict[int, TalentVerificationRequest] = {}
    for user_talent in user_talents:
        user_talent_id = int(user_talent.id)
        talent_id = int(user_talent.talent_id) if user_talent.talent_id is not None else None
        talent_name_key = _normalize_talent_name(getattr(user_talent.talent, "name", None))
        if user_talent_id in by_user_talent:
            result[user_talent_id] = by_user_talent[user_talent_id]
        elif talent_id is not None and talent_id in by_talent:
            result[user_talent_id] = by_talent[talent_id]
        elif talent_name_key in by_name:
            result[user_talent_id] = by_name[talent_name_key]
    return result


async def _verified_talent_items(session: AsyncSession, *, user_id: int) -> list[UserVerifiedTalentItem]:
    stmt = (
        select(TalentVerificationRequest)
        .where(
            TalentVerificationRequest.requester_user_id == user_id,
            TalentVerificationRequest.status == "APPROVED",
            TalentVerificationRequest.deleted_at.is_(None),
        )
        .order_by(TalentVerificationRequest.decided_at.desc().nullslast(), TalentVerificationRequest.created_at.desc(), TalentVerificationRequest.id.desc())
    )
    rows = list((await session.execute(stmt)).scalars().all())
    seen: set[tuple[int | None, int | None, str]] = set()
    items: list[UserVerifiedTalentItem] = []
    for row in rows:
        key = (
            int(row.user_talent_id) if row.user_talent_id is not None else None,
            int(row.talent_id) if row.talent_id is not None else None,
            _normalize_talent_name(row.talent_name),
        )
        if key in seen:
            continue
        seen.add(key)
        items.append(
            UserVerifiedTalentItem(
                verification_request_id=int(row.id),
                user_talent_id=int(row.user_talent_id) if row.user_talent_id is not None else None,
                talent_id=int(row.talent_id) if row.talent_id is not None else None,
                talent_name=row.talent_name,
                talent_category=row.talent_category,
                verification_type=row.verification_type,
                verification_type_label=TALENT_VERIFICATION_TYPE_LABELS.get(row.verification_type, row.verification_type),
                verified_at=row.decided_at,
                display_on_profile=True,
            )
        )
    return items


def _user_talent_response(
    user_talent: UserTalent,
    verification_request: TalentVerificationRequest | None = None,
) -> UserTalentResponse:
    verification = _talent_verification_summary(verification_request)
    return UserTalentResponse(
        id=user_talent.id,
        talent=_talent_response(user_talent.talent),
        proficiency_level=user_talent.proficiency_level,
        notes=user_talent.notes,
        talent_details=user_talent.talent_details,
        verification=verification,
        verification_status=verification.status if verification else None,
        is_verified=bool(verification and verification.status == "APPROVED"),
        verified_at=verification.verified_at if verification else None,
        display_on_profile=bool(verification and verification.display_on_profile),
    )


@router.post(
    "/token/refresh", response_model=TokenRefreshResponse, tags=["user"],
    openapi_extra={"summary": "로그인 토큰 갱신", "security": [], "description": (
        "JSON {refresh_token: token.refresh}로 새 access를 발급합니다. Authorization과 DID 토큰은 필요 없습니다. "
        "기존 refresh는 교체/연장하지 않으며 60일 만료 후 재로그인이 필요합니다. "
        "만료 토큰은 HTTP 401 TOKEN_EXPIRED, 잘못된 유형·서명 또는 탈퇴/차단 계정은 HTTP 401 INVALID_TOKEN입니다. "
        "서버 장애·네트워크 타임아웃은 로그아웃 사유가 아닙니다. X-Client-Trace-ID(UUID)를 보내면 진단 로그를 연결할 수 있으며 "
        "응답 X-Request-ID를 오류 제보에 사용하세요. 갱신 시 가입·약관 동의·제재 상태는 변경하지 않습니다."
    ), "parameters": [{"name": "X-Client-Trace-ID", "in": "header", "required": False,
                         "description": "토큰이 없는 요청도 앱 진단과 연결하기 위한 임의 UUID. 인증 수단이 아닙니다.",
                         "schema": {"type": "string", "format": "uuid"}}],
       "responses": {"200": {"headers": {"X-Request-ID": {"schema": {"type": "string", "format": "uuid"}, "description": "서버 진단 요청 ID"}}},
                     "401": {"description": "TOKEN_EXPIRED 또는 INVALID_TOKEN; 만료·잘못된 refresh 또는 사용 불가 계정"}}},
)
async def refresh_login_token(
    request: TokenRefreshRequest,
    response: Response,
    db: AsyncSession = Depends(get_async_db),
):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    try:
        claims = decode_session_token(request.refresh_token, JWT_SECRET_KEY, token_kind="refresh")
        # Read only the fields required for renewal; account status is never changed.
        user = (await db.execute(select(User.id, User.email, User.status).where(
            User.id == claims["user_id"], User.deleted_at.is_(None),
        ))).first()
        if user is None or user.status not in {UserStatus.ACTIVE, UserStatus.USER_INFO_PENDING}:
            raise auth_error("INVALID_TOKEN", "ACCOUNT_UNAVAILABLE", user_id=claims["user_id"])
        now = datetime.utcnow()
        expiration = min(now + timedelta(days=30), datetime.utcfromtimestamp(claims["exp"]))
        remaining = int((expiration - now).total_seconds())
        refresh_remaining = int((datetime.utcfromtimestamp(claims["exp"]) - now).total_seconds())
        if remaining < 1 or refresh_remaining < 1:
            raise auth_error("TOKEN_EXPIRED", "EXPIRED", user_id=user.id)
        access = generate_jwt_token(user.id, user.email or "", expires_at=expiration)
        log_auth_event("refresh_succeeded", user_id=user.id)
        return TokenRefreshResponse(token={"access": access, "refresh": request.refresh_token},
                                    access_expires_in=remaining, refresh_expires_in=refresh_remaining)
    except HTTPException as exc:
        log_auth_event("refresh_rejected", user_id=getattr(exc, "verified_user_id", None),
                       code=exc.detail["code"], reason=getattr(exc, "auth_reason", "INVALID_TOKEN"))
        raise


@router.post(
    "/logout/",
    response_model=LogoutResponse,
    tags=["user"],
    include_in_schema=False,
)
@router.post(
    "/logout",
    response_model=LogoutResponse,
    tags=["user"],
    openapi_extra={
        "summary": "로그아웃",
        "description": (
            "현재 로그인 사용자의 서버 측 로그아웃 정리를 수행합니다. "
            "FCM 토큰 또는 device_id를 보내면 해당 기기만, deactivate_all_devices=true면 모든 활성 푸시 토큰을 비활성화합니다. "
            "현재 JWT/DID는 stateless/신원증명 구조라 로그아웃 시 서버에서 폐기하지 않습니다."
        ),
    },
)
async def logout(
    request: LogoutRequest | None = Body(None),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    request = request or LogoutRequest()
    user_id = int(user_data["user_id"])
    fcm_token = (request.fcm_token or "").strip()
    device_id = (request.device_id or "").strip()

    conditions = [
        UserPushToken.user_id == user_id,
        UserPushToken.deleted_at.is_(None),
        UserPushToken.is_active.is_(True),
    ]
    push_token_scope = "none"
    if request.deactivate_all_devices or (not fcm_token and not device_id):
        push_token_scope = "deactivated_all"
    else:
        matched_conditions = []
        if fcm_token:
            matched_conditions.append(UserPushToken.fcm_token == fcm_token)
        if device_id:
            matched_conditions.append(UserPushToken.device_id == device_id)
        conditions.append(or_(*matched_conditions))
        push_token_scope = "matched_device"

    result = await db.execute(select(UserPushToken).where(*conditions))
    tokens = list(result.scalars().all())
    now = datetime.utcnow()
    for token_row in tokens:
        token_row.is_active = False
        token_row.last_seen_at = now

    await db.commit()
    log_auth_event("logout_requested", user_id=user_id, reason=request.reason or "UNSPECIFIED")
    return LogoutResponse(
        deactivated_push_token_count=len(tokens),
        push_token_scope=push_token_scope,
    )


@router.post(
    "/signup/",
    response_model=SendVerificationEmailResponse,
    tags=["user"],
    include_in_schema=False,
)
@router.post(
    "/signup",
    response_model=SendVerificationEmailResponse,
    tags=["user"],
    openapi_extra={
        "summary": "회원가입 (이메일 인증 발송)",
        "description": "가입 이메일 인증 코드를 발송합니다. SIGNUP_USER 요청에서는 real_name을 함께 보내면 회원가입 실명으로 저장합니다.",
    },
)
async def signup(
    request: SendVerificationEmailRequest,
    locale: str | None = Query(None, description="응답 메시지 locale. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
):
    """가입할 이메일을 보내면 인증 코드가 발송됩니다. 인증 코드는 다음 단계(가입 인증 코드 검증)에서 사용합니다."""
    try:
        response_locale = _auth_locale(locale, accept_language)
        email = request.email.strip().lower()
        real_name = request.real_name.strip() if request.real_name else None

        session = db
        from app.services.user_identity_service import lock_identity
        await lock_identity(session, "email", email)
        # 기존 사용자 확인 (탈퇴하지 않은 사용자만)
        stmt = select(User).where(and_(func.lower(func.btrim(User.email)) == email, User.deleted_at.is_(None))).with_for_update()
        result = await session.execute(stmt)
        existing_user = result.scalar_one_or_none()

        # 새 인증코드 생성
        verification_code = generate_verification_code()
        expires_at = datetime.utcnow() + timedelta(minutes=VERIFICATION_CODE_EXPIRY_MINUTES)

        if existing_user:
            # Active 계정만 중복 가입 체크 (USER_INFO_PENDING과 ACTIVE 상태)
            if existing_user.status != UserStatus.EMAIL_PENDING:
                return SendVerificationEmailResponse(
                    success=False,
                    error=translate("auth.email_already_registered", response_locale),
                )

            existing_user.verification_code = verification_code
            existing_user.verification_expires_at = expires_at
            existing_user.status = UserStatus.EMAIL_PENDING
            existing_user.verified_at = None
            if real_name:
                existing_user.real_name = real_name
        else:
            # 새 사용자 생성
            user = User(
                email=email,
                real_name=real_name,
                verification_code=verification_code,
                status=UserStatus.EMAIL_PENDING,
                verification_expires_at=expires_at,
            )
            session.add(user)

        await session.commit()

        with measure("ses"):
            email_sent = await run_in_threadpool(EmailUtil.send_templated_email, email, "validate_code", {"code_type": "회원가입", "validation_code": verification_code})

        if not email_sent:
            return SendVerificationEmailResponse(success=False, error=translate("auth.email_send_failed", response_locale))

        log_auth_event("signup_code_sent")

        return SendVerificationEmailResponse(
            success=True,
            message=translate("auth.verification_code_sent", response_locale),
            user_status=UserStatus.EMAIL_PENDING,
            expires_in=VERIFICATION_CODE_EXPIRY_MINUTES * 60,
        )

    except IntegrityError as exc:
        await db.rollback()
        from app.services.user_identity_service import is_active_identity_conflict
        if not is_active_identity_conflict(exc):
            raise HTTPException(500, detail="서버 오류가 발생했습니다.") from None
        return SendVerificationEmailResponse(success=False, error=translate("auth.email_already_registered", response_locale))
    except Exception as e:
        log_auth_event("login_failed", code="INTERNAL_SERVER_ERROR", reason=type(e).__name__)
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.post("/signin/", response_model=SendVerificationEmailResponse, tags=["user"], include_in_schema=False)
@router.post("/signin", response_model=SendVerificationEmailResponse, tags=["user"], openapi_extra={"summary": "로그인 (이메일 인증 발송)"})
async def signin(
    request: SendVerificationEmailRequest,
    locale: str | None = Query(None, description="응답 메시지 locale. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
):
    """로그인할 이메일을 보내면 인증 코드가 발송됩니다. 인증 코드는 다음 단계(로그인 인증 코드 검증)에서 사용 후 토큰을 받습니다."""
    try:
        response_locale = _auth_locale(locale, accept_language)
        email = request.email.strip().lower()

        async for session in get_async_db():
            # 기존 사용자 확인 (탈퇴하지 않은 사용자만)
            stmt = select(User).where(
                and_(
                    func.lower(func.btrim(User.email)) == email,
                    or_(User.status == UserStatus.ACTIVE, User.status == UserStatus.USER_INFO_PENDING),
                    User.deleted_at.is_(None)
                )
            )
            result = await session.execute(stmt)
            user = result.scalar_one_or_none()

            if not user:
                return SendVerificationEmailResponse(success=False, error=translate("auth.email_not_found", response_locale))

            # 새 인증코드 생성
            verification_code = generate_verification_code()
            expires_at = datetime.utcnow() + timedelta(minutes=VERIFICATION_CODE_EXPIRY_MINUTES)

            user.login_verification_code = verification_code
            user.login_verification_expires_at = expires_at

            await session.commit()

            with measure("ses"):
                email_sent = True if _is_stage_app_review_login(email) else await run_in_threadpool(EmailUtil.send_templated_email, email, "validate_code", {"code_type": "로그인", "validation_code": verification_code})

            if not email_sent:
                return SendVerificationEmailResponse(success=False, error=translate("auth.email_send_failed", response_locale))

            log_auth_event("signin_code_sent")

            return SendVerificationEmailResponse(
                success=True,
                message=translate("auth.verification_code_sent", response_locale),
                user_status=UserStatus.ACTIVE,
                expires_in=VERIFICATION_CODE_EXPIRY_MINUTES * 60,
            )

    except Exception as e:
        log_auth_event("login_failed", code="INTERNAL_SERVER_ERROR", reason=type(e).__name__)
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.post("/validate_code/", response_model=ValidateVerificationCodeResponse, tags=["user"], include_in_schema=False)
@router.post("/validate_code", response_model=ValidateVerificationCodeResponse, tags=["user"], openapi_extra={"summary": "가입 인증 코드 검증"})
async def validate_code(
    request: ValidateVerificationCodeRequest,
    locale: str | None = Query(None, description="응답 메시지 locale. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
):
    """회원가입 시 발송된 6자리 인증 코드를 검증합니다. 성공 시 프로필 입력 단계로 넘어갑니다. (토큰은 로그인 인증 코드 검증에서 발급)"""
    try:
        response_locale = _auth_locale(locale, accept_language)
        email = request.email.strip().lower()
        code = request.code

        async for session in get_async_db():
            # 사용자 정보 조회 (탈퇴하지 않은 사용자만)
            stmt = select(User).where(
                and_(
                    func.lower(func.btrim(User.email)) == email,
                    User.status == UserStatus.EMAIL_PENDING,
                    User.verification_expires_at > datetime.utcnow(),
                    User.deleted_at.is_(None)
                )
            )
            result = await session.execute(stmt)
            user = result.scalar_one_or_none()

            if not user:
                log_auth_event("code_verification_rejected", code="INVALID_REQUEST")
                return ValidateVerificationCodeResponse(success=False, error="INVALID_REQUEST", verified=False, status=UserStatus.EMAIL_PENDING)

            # 인증 코드 검증
            if user.verification_code != code and not _is_auth_code_bypass_email(email):
                log_auth_event("code_verification_rejected", code="INVALID_CODE")
                return ValidateVerificationCodeResponse(success=False, error="INVALID_CODE", verified=False, status=UserStatus.EMAIL_PENDING)

            # 인증 성공 - 상태 업데이트
            user.status = UserStatus.USER_INFO_PENDING
            user.verified_at = datetime.utcnow()
            user.verification_code = None
            user.verification_expires_at = None

            await session.commit()

            log_auth_event("signup_code_verified", user_id=user.id)

            return ValidateVerificationCodeResponse(
                success=True,
                message=translate("auth.verification_completed", response_locale),
                verified=True,
                status=UserStatus.USER_INFO_PENDING,
            )

    except Exception as e:
        log_auth_event("login_failed", code="INTERNAL_SERVER_ERROR", reason=type(e).__name__)
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.post(
    "/validate_signin_code/",
    response_model=ValidateVerificationCodeResponse,
    tags=["user"],
    include_in_schema=False,
)
@router.post(
    "/validate_signin_code",
    response_model=ValidateVerificationCodeResponse,
    tags=["user"],
    openapi_extra={
        "summary": "로그인 인증 코드 검증",
        "description": "로그인 인증 코드를 검증하고, ACTIVE 사용자는 가입증명 VP 검증까지 통과해야 access·refresh 토큰을 발급합니다. USER_INFO_PENDING 사용자는 가입증명 발급 전 온보딩 단계이므로 프로필 완료까지 로그인을 허용합니다.",
    },
)
async def validate_signin_code(
    request: ValidateVerificationCodeRequest,
    locale: str | None = Query(None, description="응답 메시지 locale. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
):
    """로그인 시 발송된 6자리 인증 코드를 검증합니다. 성공 시 access·refresh 토큰을 받습니다. 이후 API 호출 시 Authorization: Bearer {access} 로 보내면 됩니다."""
    try:
        response_locale = _auth_locale(locale, accept_language)
        email = request.email.strip().lower()
        code = request.code

        async for session in get_async_db():
            # 사용자 정보 조회 (탈퇴하지 않은 사용자만)
            stmt = select(User).where(
                and_(
                    func.lower(func.btrim(User.email)) == email,
                    or_(User.status == UserStatus.ACTIVE, User.status == UserStatus.USER_INFO_PENDING),
                    User.login_verification_expires_at > datetime.utcnow(),
                    User.deleted_at.is_(None)
                )
            )
            result = await session.execute(stmt)
            user = result.scalar_one_or_none()

            if not user:
                log_auth_event("code_verification_rejected", code="INVALID_REQUEST")
                return ValidateVerificationCodeResponse(success=False, error="INVALID_REQUEST", verified=False, status=UserStatus.ACTIVE)

            # 인증 코드 검증
            if user.login_verification_code != code and not (_is_auth_code_bypass_email(email) or _is_stage_app_review_login(email)):
                log_auth_event("code_verification_rejected", code="INVALID_CODE")
                return ValidateVerificationCodeResponse(success=False, error="INVALID_CODE", verified=False, status=UserStatus.ACTIVE)

            did_error, did_verification_warning = await _validate_active_user_signup_proof(user)
            if did_error:
                return ValidateVerificationCodeResponse(
                    success=False,
                    error=did_error,
                    verified=False,
                    status=UserStatus.ACTIVE,
                )

            user.login_verification_code = None
            user.login_verification_expires_at = None
            await session.commit()

            token = generate_jwt_token(user.id, user.email)
            refresh = generate_jwt_token(user.id, user.email, "refresh")

            return ValidateVerificationCodeResponse(
                success=True,
                message=translate("auth.signin_completed", response_locale),
                verified=True,
                status=user.status,
                token={"access": token, "refresh": refresh},
                did_verification_warning=did_verification_warning,
            )

    except Exception as e:
        log_auth_event("login_failed", code="INTERNAL_SERVER_ERROR", reason=type(e).__name__)
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.post(
    "/oauth/kakao",
    response_model=KakaoLoginResponse,
    tags=["user"],
    openapi_extra={
        "summary": "카카오 로그인 (웹 OAuth code 또는 네이티브 SDK access token)",
        "description": (
            "웹 OAuth는 callback의 code를 authorization_code로, 카카오 네이티브 SDK는 access_token을 전달합니다. "
            "두 값은 동시에 전달할 수 없습니다. DML 서버는 인가 코드를 교환하거나 네이티브 access token으로 카카오 "
            "사용자 정보를 검증한 뒤 기존 DML JWT(access/refresh)를 발급합니다. 제공자 토큰은 저장하거나 응답하지 "
            "않습니다. authorization_code 흐름의 redirect_uri는 카카오 개발자 콘솔 및 서버 설정과 완전히 같아야 합니다."
        ),
    },
)
async def login_with_kakao(
    request: KakaoLoginRequest,
    locale: str | None = Query(None, description="응답 메시지 locale. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
):
    """카카오 웹 OAuth 또는 네이티브 SDK 인증을 기존 사용자 인증 흐름에 연결합니다."""
    response_locale = _auth_locale(locale, accept_language)
    try:
        if request.access_token:
            identity = await get_kakao_identity_from_access_token(request.access_token)
        else:
            identity = await exchange_kakao_authorization_code(
                request.authorization_code or "",
                request.redirect_uri,
            )
        user, is_new_user = await _find_or_create_kakao_user(db, identity)
        did_error, did_verification_warning = await _validate_active_user_signup_proof(user)
        if did_error:
            log_auth_event("login_rejected", user_id=user.id, code=did_error)
            user_status = user.status
            profile_completion_required = user_status == UserStatus.USER_INFO_PENDING
            await db.rollback()
            return KakaoLoginResponse(
                success=False,
                error=did_error,
                user_status=user_status,
                is_new_user=is_new_user,
                profile_completion_required=profile_completion_required,
            )

        await db.commit()
        return KakaoLoginResponse(
            success=True,
            message="카카오 로그인이 완료되었습니다." if response_locale == "ko" else "Kakao login completed.",
            user_status=user.status,
            token={
                "access": generate_jwt_token(user.id, user.email or identity.email),
                "refresh": generate_jwt_token(user.id, user.email or identity.email, "refresh"),
            },
            is_new_user=is_new_user,
            profile_completion_required=user.status == UserStatus.USER_INFO_PENDING,
            did_verification_warning=did_verification_warning,
        )
    except KakaoOAuthError as exc:
        await db.rollback()
        logger.info("카카오 로그인 실패 code=%s status=%s", exc.code, exc.status_code)
        log_auth_event("login_rejected", code=exc.code)
        return KakaoLoginResponse(success=False, error=exc.code, message=exc.message)
    except IntegrityError as exc:
        await db.rollback()
        logger.error("카카오 로그인 DB 오류 type=IntegrityError constraint=%s", _integrity_constraint_name(exc))
        return KakaoLoginResponse(success=False, error="KAKAO_LOGIN_FAILED", message="카카오 로그인 처리 중 오류가 발생했습니다.")
    except Exception as exc:
        await db.rollback()
        logger.error("카카오 로그인 처리 중 예기치 않은 오류 type=%s", type(exc).__name__)
        return KakaoLoginResponse(success=False, error="KAKAO_LOGIN_FAILED", message="카카오 로그인 처리 중 오류가 발생했습니다.")


@router.post(
    "/oauth/naver",
    response_model=NaverLoginResponse,
    tags=["user"],
    openapi_extra={
        "summary": "네이버 로그인 (웹 OAuth code 또는 네이티브 SDK access token)",
        "description": (
            "웹 OAuth는 callback의 code와 state를 authorization_code, state로 전달하고, 네이버 네이티브 SDK는 "
            "access_token을 전달합니다. 두 값은 동시에 전달할 수 없습니다. DML 서버는 인가 코드를 교환하거나 "
            "네이티브 access token으로 네이버 사용자 정보를 검증한 뒤 기존 DML JWT(access/refresh)를 발급합니다. "
            "제공자 토큰은 저장하거나 응답하지 않습니다. authorization_code 흐름의 redirect_uri는 네이버 개발자 "
            "콘솔 및 서버 설정과 완전히 같아야 하며, 이메일 동의가 필요합니다."
        ),
    },
)
async def login_with_naver(
    request: NaverLoginRequest,
    locale: str | None = Query(None, description="응답 메시지 locale. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
):
    """네이버 웹 OAuth 또는 네이티브 SDK 인증을 기존 사용자 인증 흐름에 연결합니다."""
    response_locale = _auth_locale(locale, accept_language)
    try:
        if request.access_token:
            identity = await get_naver_identity_from_access_token(request.access_token)
        else:
            identity = await exchange_naver_authorization_code(
                request.authorization_code or "",
                request.state or "",
                request.redirect_uri,
            )
        user, is_new_user = await _find_or_create_oauth_user(
            db,
            identity,
            provider="naver",
            account_id_field="naver_account_id",
        )
        did_error, did_verification_warning = await _validate_active_user_signup_proof(user)
        if did_error:
            log_auth_event("login_rejected", user_id=user.id, code=did_error)
            user_status = user.status
            await db.rollback()
            return NaverLoginResponse(
                success=False,
                error=did_error,
                user_status=user_status,
                is_new_user=is_new_user,
                profile_completion_required=user_status == UserStatus.USER_INFO_PENDING,
            )
        await db.commit()
        return NaverLoginResponse(
            success=True,
            message="네이버 로그인이 완료되었습니다." if response_locale == "ko" else "Naver login completed.",
            user_status=user.status,
            token={
                "access": generate_jwt_token(user.id, user.email or identity.email),
                "refresh": generate_jwt_token(user.id, user.email or identity.email, "refresh"),
            },
            is_new_user=is_new_user,
            profile_completion_required=user.status == UserStatus.USER_INFO_PENDING,
            did_verification_warning=did_verification_warning,
        )
    except OAuthProviderError as exc:
        await db.rollback()
        logger.info("네이버 로그인 실패 code=%s status=%s", exc.code, exc.status_code)
        log_auth_event("login_rejected", code=exc.code)
        return NaverLoginResponse(success=False, error=exc.code, message=exc.message)
    except Exception as exc:
        await db.rollback()
        logger.error("네이버 로그인 처리 중 예기치 않은 오류 type=%s", type(exc).__name__)
        return NaverLoginResponse(success=False, error="NAVER_LOGIN_FAILED", message="네이버 로그인 처리 중 오류가 발생했습니다.")


@router.post(
    "/oauth/google",
    response_model=GoogleLoginResponse,
    tags=["user"],
    openapi_extra={
        "summary": "Google 로그인 (웹 OAuth code 또는 네이티브 SDK access token)",
        "description": (
            "웹 OAuth는 callback의 code를 authorization_code로 전달하고, Google 네이티브 SDK는 access_token을 "
            "전달합니다. 두 값은 동시에 전달할 수 없습니다. DML 서버는 인가 코드를 교환하거나 네이티브 access token으로 "
            "Google 사용자 정보를 검증한 뒤 기존 DML JWT(access/refresh)를 발급합니다. PKCE를 사용한 웹 인가 요청이면 "
            "동일한 code_verifier를 반드시 포함합니다. 제공자 토큰은 저장하거나 응답하지 않습니다. authorization_code "
            "흐름의 redirect_uri는 Google Cloud 및 서버 설정과 완전히 같아야 하고, openid email scope와 검증된 이메일이 필요합니다."
        ),
    },
)
async def login_with_google(
    request: GoogleLoginRequest,
    locale: str | None = Query(None, description="응답 메시지 locale. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
):
    """Google 웹 OAuth 또는 네이티브 SDK 인증을 기존 사용자 인증 흐름에 연결합니다."""
    response_locale = _auth_locale(locale, accept_language)
    try:
        if request.access_token:
            identity = await get_google_identity_from_access_token(request.access_token)
        else:
            identity = await exchange_google_authorization_code(
                request.authorization_code or "",
                request.redirect_uri,
                request.code_verifier,
            )
        user, is_new_user = await _find_or_create_oauth_user(
            db,
            identity,
            provider="google",
            account_id_field="google_account_id",
        )
        did_error, did_verification_warning = await _validate_active_user_signup_proof(user)
        if did_error:
            log_auth_event("login_rejected", user_id=user.id, code=did_error)
            user_status = user.status
            await db.rollback()
            return GoogleLoginResponse(
                success=False,
                error=did_error,
                user_status=user_status,
                is_new_user=is_new_user,
                profile_completion_required=user_status == UserStatus.USER_INFO_PENDING,
            )
        await db.commit()
        return GoogleLoginResponse(
            success=True,
            message="Google 로그인이 완료되었습니다." if response_locale == "ko" else "Google login completed.",
            user_status=user.status,
            token={
                "access": generate_jwt_token(user.id, user.email or identity.email),
                "refresh": generate_jwt_token(user.id, user.email or identity.email, "refresh"),
            },
            is_new_user=is_new_user,
            profile_completion_required=user.status == UserStatus.USER_INFO_PENDING,
            did_verification_warning=did_verification_warning,
        )
    except OAuthProviderError as exc:
        await db.rollback()
        logger.info("Google 로그인 실패 code=%s status=%s", exc.code, exc.status_code)
        log_auth_event("login_rejected", code=exc.code)
        return GoogleLoginResponse(success=False, error=exc.code, message=exc.message)
    except Exception as exc:
        await db.rollback()
        logger.error("Google 로그인 처리 중 예기치 않은 오류 type=%s", type(exc).__name__)
        return GoogleLoginResponse(success=False, error="GOOGLE_LOGIN_FAILED", message="Google 로그인 처리 중 오류가 발생했습니다.")


@router.post(
    "/oauth/apple",
    response_model=AppleLoginResponse,
    tags=["user"],
    openapi_extra={
        "summary": "Apple 로그인 (네이티브 identity token)",
        "description": (
            "Apple 네이티브 SDK가 반환한 identity_token(JWT)을 전달합니다. DML 서버는 Apple 공개 JWKS로 "
            "서명, issuer, audience, 만료를 검증한 뒤 기존 DML JWT(access/refresh)를 발급합니다. "
            "identity token은 저장하거나 응답하지 않습니다. Apple은 이메일을 최초 동의 시에만 제공할 수 있으므로, "
            "같은 Apple 계정의 재로그인은 Apple sub 식별자로 처리합니다. 탈퇴 계정은 보존하고 재가입은 새 사용자 ID로 생성합니다."
        ),
    },
)
async def login_with_apple(
    request: AppleLoginRequest,
    locale: str | None = Query(None, description="응답 메시지 locale. ko 또는 en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
):
    """Verify an Apple native identity token and connect it to the existing user flow."""
    response_locale = _auth_locale(locale, accept_language)
    try:
        identity = await get_apple_identity_from_identity_token(request.identity_token, request.nonce)
        user, is_new_user = await _find_or_create_oauth_user(
            db,
            identity,
            provider="apple",
            account_id_field="apple_account_id",
        )
        did_error, did_verification_warning = await _validate_active_user_signup_proof(user)
        if did_error:
            log_auth_event("login_rejected", user_id=user.id, code=did_error)
            user_status = user.status
            await db.rollback()
            return AppleLoginResponse(
                success=False,
                error=did_error,
                user_status=user_status,
                is_new_user=is_new_user,
                profile_completion_required=user_status == UserStatus.USER_INFO_PENDING,
            )
        await db.commit()
        return AppleLoginResponse(
            success=True,
            message="Apple 로그인이 완료되었습니다." if response_locale == "ko" else "Apple login completed.",
            user_status=user.status,
            token={
                "access": generate_jwt_token(user.id, user.email or identity.email or ""),
                "refresh": generate_jwt_token(user.id, user.email or identity.email or "", "refresh"),
            },
            is_new_user=is_new_user,
            profile_completion_required=user.status == UserStatus.USER_INFO_PENDING,
            did_verification_warning=did_verification_warning,
        )
    except OAuthProviderError as exc:
        await db.rollback()
        logger.info("Apple 로그인 실패 code=%s status=%s", exc.code, exc.status_code)
        log_auth_event("login_rejected", code=exc.code)
        return AppleLoginResponse(success=False, error=exc.code, message=exc.message)
    except Exception as exc:
        await db.rollback()
        logger.error("Apple 로그인 처리 중 예기치 않은 오류 type=%s", type(exc).__name__)
        return AppleLoginResponse(success=False, error="APPLE_LOGIN_FAILED", message="Apple 로그인 처리 중 오류가 발생했습니다.")


@router.get(
    "/profile-tag-options",
    response_model=ProfileTagOptionsResponse,
    tags=["profile"],
    openapi_extra={"summary": "프로필 태그 옵션 조회 (B4 희망활동)"},
)
async def get_profile_tag_options(
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    db: AsyncSession = Depends(get_async_db),
):
    """프로필 입력 화면에서 '관심공간·희망활동·역할 참여 의사' 선택지 목록을 가져올 때 사용합니다. 로그인 없이 호출 가능합니다."""
    try:
        async for session in get_async_db():
            response_locale = _auth_locale(locale, accept_language)
            stmt = (
                select(ProfileTag)
                .where(ProfileTag.deleted_at.is_(None), ProfileTag.is_active.is_(True))
                .order_by(ProfileTag.category, ProfileTag.sort_order, ProfileTag.id)
            )
            result = await session.execute(stmt)
            rows = result.scalars().all()
            interest_spaces = []
            interest_activities = []
            role_participation_intention = []
            for r in rows:
                item = ProfileTagItem(
                    id=r.id,
                    category=r.category,
                    label=_profile_tag_display_label(r.label, response_locale),
                    sort_order=r.sort_order,
                )
                if r.category == PROFILE_TAG_CATEGORY_INTEREST_SPACES:
                    interest_spaces.append(item)
                elif r.category == PROFILE_TAG_CATEGORY_INTEREST_ACTIVITIES:
                    interest_activities.append(item)
                elif r.category == PROFILE_TAG_CATEGORY_ROLE_PARTICIPATION:
                    role_participation_intention.append(item)
            return ProfileTagOptionsResponse(
                interest_spaces=interest_spaces,
                interest_activities=interest_activities,
                role_participation_intention=role_participation_intention,
            )
    except Exception as e:
        logger.error(f"프로필 태그 옵션 조회 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.get("/me", response_model=UserProfileResponse, tags=["profile"], openapi_extra={"summary": "내 프로필 조회"})
async def get_my_profile(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """로그인한 사용자의 기본 프로필(닉네임, 지역, 소개, 토큰 수 등)을 조회합니다. 헤더에 Authorization 필요."""
    try:
        async for session in get_async_db():
            stmt = select(User).where(and_(User.id == user_data["user_id"], User.deleted_at.is_(None)))
            result = await session.execute(stmt)
            user = result.scalar_one_or_none()

            if not user:
                raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

            # 참여 토큰(Presence Token) 총 개수 조회
            presence_stmt = select(func.coalesce(func.sum(Token.amount), 0)).where(
                and_(Token.user_id == user.id, Token.token_type == TokenType.PRESENCE)
            )
            presence_result = await session.execute(presence_stmt)
            presence_token_count = float(presence_result.scalar())

            # 케어 토큰(Care Token) 총 개수 조회
            care_stmt = select(func.coalesce(func.sum(Token.amount), 0)).where(and_(Token.user_id == user.id, Token.token_type == TokenType.CARE))
            care_result = await session.execute(care_stmt)
            care_token_count = float(care_result.scalar())
            role_summary = await _build_user_role_summary(session, user.id)
            login_methods = []
            if user.email:
                login_methods.append("EMAIL")
            if user.kakao_account_id:
                login_methods.append("KAKAO")
            if user.naver_account_id:
                login_methods.append("NAVER")
            if user.google_account_id:
                login_methods.append("GOOGLE")
            if user.apple_account_id:
                login_methods.append("APPLE")

            return UserProfileResponse(
                id=user.id,
                did_id=user.did_id,
                member_type=user.member_type or "GENERAL",
                real_name=user.real_name,
                phone_number=user.phone_number,
                contact_email=user.email or user.contact_email,
                nickname=user.nickname,
                region=user.region,
                affiliation=user.affiliation,
                introduce=user.introduce,
                birth_year=user.birth_year,
                status=user.status,
                email=user.email,
                login_methods=login_methods,
                profile_image=user.profile_image,
                presence_token_count=presence_token_count,
                care_token_count=care_token_count,
                score=user.score or 0.0,
                level=user.level or 1,
                role_summary=role_summary,
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"프로필 조회 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.put(
    "/me",
    response_model=UserProfileResponse,
    tags=["profile"],
    openapi_extra={
        "summary": "내 프로필 수정",
        "description": "[B10] 회원가입 프로필 입력 완료 시 USER_INFO_PENDING -> ACTIVE 전환과 함께 가입증명(scType=3)을 비동기로 요청하고, 발급 응답의 vcType을 저장합니다. 이후 ACTIVE 사용자 로그인 시 가입증명 VP 검증까지 통과해야 토큰이 발급됩니다.",
    },
)
async def update_my_profile(
    request: UserProfileUpdateRequest,
    background_tasks: BackgroundTasks,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """닉네임, 지역, 소속, 자기소개, 출생연도, 프로필 이미지 URL 중 변경할 필드만 보내면 반영됩니다. Authorization 필요."""
    try:
        async for session in get_async_db():
            stmt = select(User).where(and_(User.id == user_data["user_id"], User.deleted_at.is_(None)))
            result = await session.execute(stmt)
            user = result.scalar_one_or_none()

            if not user:
                raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

            if request.member_type is not None:
                user.member_type = request.member_type
            if request.real_name is not None:
                user.real_name = request.real_name.strip() or None
            if request.phone_number is not None:
                user.phone_number = request.phone_number
            if request.contact_email is not None and not (user.email or "").strip():
                user.contact_email = request.contact_email
            if request.nickname is not None:
                user.nickname = request.nickname
            if request.region is not None:
                user.region = request.region
            if request.affiliation is not None:
                user.affiliation = request.affiliation
            if request.introduce is not None:
                user.introduce = request.introduce
            if request.birth_year is not None:
                user.birth_year = request.birth_year
            if request.profile_image is not None:
                user.profile_image = request.profile_image

            # USER_INFO_PENDING 상태에서 ACTIVE로 변경되는 경우에만 DID 발급
            should_issue_did = False
            if user.status == UserStatus.USER_INFO_PENDING and request.complete_signup:
                await assert_signup_consents(session, int(user.id), request.age_over_14_confirmed)
                require_contact_profile(user)
                user.status = UserStatus.ACTIVE
                should_issue_did = True

            await session.commit()
            await session.refresh(user)

            if should_issue_did:
                background_tasks.add_task(issue_signup_membership_proof, user.id)

            # 참여 토큰(Presence Token) 총 개수 조회
            presence_stmt = select(func.coalesce(func.sum(Token.amount), 0)).where(
                and_(Token.user_id == user.id, Token.token_type == TokenType.PRESENCE)
            )
            presence_result = await session.execute(presence_stmt)
            presence_token_count = float(presence_result.scalar())

            # 케어 토큰(Care Token) 총 개수 조회
            care_stmt = select(func.coalesce(func.sum(Token.amount), 0)).where(and_(Token.user_id == user.id, Token.token_type == TokenType.CARE))
            care_result = await session.execute(care_stmt)
            care_token_count = float(care_result.scalar())
            role_summary = await _build_user_role_summary(session, user.id)

            return UserProfileResponse(
                id=user.id,
                did_id=user.did_id,
                member_type=user.member_type or "GENERAL",
                real_name=user.real_name,
                phone_number=user.phone_number,
                contact_email=user.email or user.contact_email,
                nickname=user.nickname,
                region=user.region,
                affiliation=user.affiliation,
                introduce=user.introduce,
                birth_year=user.birth_year,
                status=user.status,
                email=user.email,
                profile_image=user.profile_image,
                presence_token_count=presence_token_count,
                care_token_count=care_token_count,
                score=user.score or 0.0,
                level=user.level or 1,
                role_summary=role_summary,
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"프로필 수정 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.get("/me/profile", response_model=UserProfileDetailResponse, tags=["profile"], openapi_extra={"summary": "프로필 상세 조회 (B3+B4+재능)"})
async def get_my_profile_detail(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """프로필 구성 화면에 필요한 전체 정보를 한 번에 가져옵니다. 기본정보, 관심분야(태그), 등록한 재능 목록과 재능별 상세가 포함됩니다. Authorization 필요."""
    try:
        async for session in get_async_db():
            stmt = select(User).where(and_(User.id == user_data["user_id"], User.deleted_at.is_(None)))
            result = await session.execute(stmt)
            user = result.scalar_one_or_none()
            if not user:
                raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

            profile_stmt = select(UserProfile).where(
                and_(UserProfile.user_id == user.id, UserProfile.deleted_at.is_(None))
            )
            profile_result = await session.execute(profile_stmt)
            profile = profile_result.scalar_one_or_none()

            presence_stmt = select(func.coalesce(func.sum(Token.amount), 0)).where(
                and_(Token.user_id == user.id, Token.token_type == TokenType.PRESENCE)
            )
            care_stmt = select(func.coalesce(func.sum(Token.amount), 0)).where(
                and_(Token.user_id == user.id, Token.token_type == TokenType.CARE)
            )
            presence_count = float((await session.execute(presence_stmt)).scalar())
            care_count = float((await session.execute(care_stmt)).scalar())
            role_summary = await _build_user_role_summary(session, user.id)

            ut_stmt = (
                select(UserTalent)
                .options(selectinload(UserTalent.talent))
                .where(and_(UserTalent.user_id == user.id, UserTalent.deleted_at.is_(None)))
            )
            ut_result = await session.execute(ut_stmt)
            user_talents = ut_result.scalars().all()
            verification_map = await _latest_talent_verification_map(session, user_id=user.id, user_talents=user_talents)
            talents_response = [_user_talent_response(ut, verification_map.get(int(ut.id))) for ut in user_talents]
            interest_spaces = profile.interest_spaces if profile else None
            interest_activities = profile.interest_activities if profile else None
            role_participation_intention = profile.role_participation_intention if profile else None
            display_badges = await _build_profile_badges(session, user.id)
            links = user_profile_link_pair(user.id)

            return UserProfileDetailResponse(
                id=user.id,
                did_id=user.did_id,
                member_type=user.member_type or "GENERAL",
                real_name=user.real_name,
                phone_number=user.phone_number,
                contact_email=user.email or user.contact_email,
                nickname=profile.nickname if profile else user.nickname,
                location=profile.location if profile else user.region,
                brief_introduction=profile.brief_introduction if profile else user.introduce,
                profile_image=profile.profile_image if profile else user.profile_image,
                profile_status=profile.status if profile else None,
                affiliation=user.affiliation,
                birth_year=user.birth_year,
                status=user.status,
                email=user.email,
                presence_token_count=presence_count,
                care_token_count=care_count,
                score=user.score or 0.0,
                level=user.level or 1,
                deep_link=links["deep_link"],
                universal_link=links["universal_link"],
                open_link=links["open_link"],
                interest_spaces=interest_spaces,
                interest_activities=interest_activities,
                role_participation_intention=role_participation_intention,
                interest_spaces_labels=await _profile_tag_labels(session, PROFILE_TAG_CATEGORY_INTEREST_SPACES, interest_spaces),
                interest_activities_labels=await _profile_tag_labels(session, PROFILE_TAG_CATEGORY_INTEREST_ACTIVITIES, interest_activities),
                role_participation_intention_labels=await _profile_tag_labels(session, PROFILE_TAG_CATEGORY_ROLE_PARTICIPATION, role_participation_intention),
                role_summary=role_summary,
                talents=talents_response,
                verified_talents=await _verified_talent_items(session, user_id=user.id),
                display_badges=display_badges,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"프로필 상세 조회 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.get(
    "/me/summary",
    response_model=UserMypageSummaryResponse,
    tags=["profile"],
    openapi_extra={
        "summary": "마이페이지 요약 조회",
        "description": (
            "Figma MYPAGE-01에서 사용하는 집계 응답입니다. "
            "팔로잉 수, 공유 URL, 다음 레벨까지 남은 포인트, 최근 활동, 역할/권한, 최근 참여 공간, 피어그룹 요약을 반환합니다."
        ),
    },
)
async def get_my_page_summary(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    try:
        async for session in get_async_db():
            user_stmt = select(User).where(and_(User.id == user_data["user_id"], User.deleted_at.is_(None)))
            user = (await session.execute(user_stmt)).scalar_one_or_none()
            if not user:
                raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

            role_summary = await _build_user_role_summary(session, user.id)

            proposed_events = (
                await session.execute(
                    select(Event)
                    .where(Event.proposer_id == user.id, Event.deleted_at.is_(None))
                    .order_by(Event.created_at.desc())
                    .limit(5)
                )
            ).scalars().all()
            joined_events = (
                await session.execute(
                    select(EventParticipant, Event)
                    .join(Event, Event.id == EventParticipant.event_id)
                    .where(
                        EventParticipant.user_id == user.id,
                        EventParticipant.deleted_at.is_(None),
                        EventParticipant.application_status != "CANCELLED",
                        Event.deleted_at.is_(None),
                    )
                    .order_by(EventParticipant.created_at.desc())
                    .limit(5)
                )
            ).all()
            owned_spaces = (
                await session.execute(
                    select(Space)
                    .where(Space.owner_id == f"u_{user.id}", Space.deleted_at.is_(None))
                    .order_by(Space.created_at.desc())
                    .limit(5)
                )
            ).scalars().all()
            joined_peer_groups = (
                await session.execute(
                    select(PeerGroupMember, PeerGroup)
                    .join(PeerGroup, PeerGroup.id == PeerGroupMember.peer_group_id)
                    .where(
                        PeerGroupMember.user_id == user.id,
                        PeerGroupMember.deleted_at.is_(None),
                        PeerGroupMember.status == "ACTIVE",
                        PeerGroup.deleted_at.is_(None),
                        PeerGroup.status == "ACTIVE",
                    )
                    .order_by(PeerGroupMember.created_at.desc())
                    .limit(5)
                )
            ).all()

            activity_candidates = []
            for event in proposed_events:
                activity_candidates.append(("event_proposed", event.title, event.created_at, event.id))
            for participant, event in joined_events:
                activity_candidates.append(("event_joined", event.title, participant.created_at, event.id))
            for space in owned_spaces:
                activity_candidates.append(("space_created", space.name, space.created_at, space.id))
            for member, group in joined_peer_groups:
                activity_candidates.append(("peer_group_joined", group.group_name, member.created_at, group.id))
            activity_candidates.sort(key=lambda item: item[2] or datetime.min, reverse=True)
            recent_activities = [
                {
                    "type": kind,
                    "title": title,
                    "occurred_at": occurred_at.isoformat() if occurred_at else None,
                    "target_id": target_id,
                }
                for kind, title, occurred_at, target_id in activity_candidates[:6]
            ]

            favorite_rows = (
                await session.execute(
                    select(Space, Event)
                    .join(Event, Event.space_id == Space.id)
                    .join(EventParticipant, EventParticipant.event_id == Event.id)
                    .options(selectinload(Space.space_images))
                    .where(
                        EventParticipant.user_id == user.id,
                        EventParticipant.deleted_at.is_(None),
                        EventParticipant.application_status != "CANCELLED",
                        Event.deleted_at.is_(None),
                        Space.deleted_at.is_(None),
                    )
                    .order_by(EventParticipant.created_at.desc())
                    .limit(12)
                )
            ).all()
            favorite_spaces: list[UserFavoriteSpaceItem] = []
            seen_space_ids: set[int] = set()
            for space, event in favorite_rows:
                if space.id in seen_space_ids:
                    continue
                seen_space_ids.add(space.id)
                favorite_spaces.append(
                    UserFavoriteSpaceItem(
                        space_id=space.id,
                        space_code=space.space_id,
                        name=space.name,
                        address=" ".join(part for part in [space.address, space.address_detail] if part),
                        thumbnail_url=_public_space_image_url(space),
                        last_event_title=event.title,
                    )
                )
                if len(favorite_spaces) >= 4:
                    break

            score = float(user.score or 0)
            next_remaining_points = next_level_remaining_points(score, user.level or 1)
            permission_label_map = {**ROLE_LABELS, **ACTION_LABELS}
            role_permissions = list(
                dict.fromkeys(
                    permission_label_map.get(code, code)
                    for code in [
                        *role_summary.active_role_codes,
                        *role_summary.allowed_action_codes,
                        *role_summary.active_roles,
                        *role_summary.allowed_actions,
                    ]
                )
            )

            peer_group_count = int(role_summary.joined_peer_group_count or 0)
            peer_group_names = [group.group_name for _member, group in joined_peer_groups[:3]]

            return UserMypageSummaryResponse(
                following_count=0,
                profile_share_url=f"/api/users/{user.id}/profile",
                next_level_remaining_points=next_remaining_points,
                recent_activities=recent_activities,
                role_permissions=role_permissions,
                favorite_spaces=favorite_spaces,
                neighborhood_summary={"region": user.region},
                peer_group_summary={"joined_count": peer_group_count, "groups": peer_group_names},
                role_summary=role_summary,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"마이페이지 요약 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.get(
    "/me/tokens",
    response_model=UserTokenListResponse,
    tags=["profile"],
    openapi_extra={
        "summary": "내 토큰 상세 이력 조회",
        "description": (
            "FE가 나의 신뢰/레벨 근거 화면에서 사용할 토큰 발급 이력을 최신순으로 조회합니다. "
            "profile 조회 응답의 presence_token_count/care_token_count는 합산 표시용이고, 이 API는 상세 이력용입니다."
        ),
    },
)
async def get_my_tokens(
    token_type: TokenType | None = Query(None, description="토큰 유형 필터. PRESENCE 또는 CARE"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    try:
        async for session in get_async_db():
            user_stmt = select(User).where(and_(User.id == user_data["user_id"], User.deleted_at.is_(None)))
            user = (await session.execute(user_stmt)).scalar_one_or_none()
            if not user:
                raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

            conditions = [Token.user_id == user.id]
            if token_type is not None:
                conditions.append(Token.token_type == token_type)

            total_count = int((await session.execute(select(func.count(Token.id)).where(*conditions))).scalar() or 0)
            token_stmt = (
                select(Token)
                .where(*conditions)
                .order_by(Token.created_at.desc(), Token.id.desc())
                .offset(offset)
                .limit(limit)
            )
            tokens = list((await session.execute(token_stmt)).scalars().all())
            summary = await get_user_token_summary(session, user.id)

            return UserTokenListResponse(
                items=[TokenResponse.model_validate(token) for token in tokens],
                total_count=total_count,
                limit=limit,
                offset=offset,
                summary=summary,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"내 토큰 이력 조회 중 오류: {e}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.get(
    "/{user_id}/profile",
    response_model=UserProfileDetailResponse,
    tags=["profile"],
    openapi_extra={
        "summary": "타 사용자 프로필 상세 조회",
        "description": (
            "타 사용자 공개 프로필을 조회합니다. Authorization은 선택입니다. "
            "토큰이 없거나 본인이 아닌 사용자를 조회하는 경우 email, did_id, birth_year, 토큰 수 등 민감 정보는 마스킹됩니다."
        ),
    },
)
async def get_user_profile_detail(
    user_id: int,
    user_data: dict | None = Depends(get_user_from_token_optional),
    db: AsyncSession = Depends(get_async_db),
):
    """타 사용자 공개 프로필을 조회합니다. Authorization은 선택이며, 본인 조회가 아니면 민감 정보는 마스킹됩니다."""
    try:
        async for session in get_async_db():
            stmt = select(User).where(and_(User.id == user_id, User.deleted_at.is_(None)))
            result = await session.execute(stmt)
            user = result.scalar_one_or_none()
            if not user:
                raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

            profile_stmt = select(UserProfile).where(
                and_(UserProfile.user_id == user.id, UserProfile.deleted_at.is_(None))
            )
            profile_result = await session.execute(profile_stmt)
            profile = profile_result.scalar_one_or_none()

            presence_stmt = select(func.coalesce(func.sum(Token.amount), 0)).where(
                and_(Token.user_id == user.id, Token.token_type == TokenType.PRESENCE)
            )
            care_stmt = select(func.coalesce(func.sum(Token.amount), 0)).where(
                and_(Token.user_id == user.id, Token.token_type == TokenType.CARE)
            )
            presence_count = float((await session.execute(presence_stmt)).scalar())
            care_count = float((await session.execute(care_stmt)).scalar())
            role_summary = await _build_user_role_summary(session, user.id)
            is_self = bool(user_data and int(user_data.get("user_id") or 0) == int(user.id))

            ut_stmt = (
                select(UserTalent)
                .options(selectinload(UserTalent.talent))
                .where(and_(UserTalent.user_id == user.id, UserTalent.deleted_at.is_(None)))
            )
            ut_result = await session.execute(ut_stmt)
            user_talents = ut_result.scalars().all()
            verification_map = await _latest_talent_verification_map(session, user_id=user.id, user_talents=user_talents)
            talents_response = [_user_talent_response(ut, verification_map.get(int(ut.id))) for ut in user_talents]
            interest_spaces = profile.interest_spaces if profile else None
            interest_activities = profile.interest_activities if profile else None
            role_participation_intention = profile.role_participation_intention if profile else None
            display_badges = await _build_profile_badges(session, user.id)
            links = user_profile_link_pair(user.id)

            return UserProfileDetailResponse(
                id=user.id,
                did_id=user.did_id if is_self else None,
                real_name=user.real_name if is_self else None,
                nickname=profile.nickname if profile else user.nickname,
                location=profile.location if profile else user.region,
                brief_introduction=profile.brief_introduction if profile else user.introduce,
                profile_image=profile.profile_image if profile else user.profile_image,
                profile_status=profile.status if profile else None,
                affiliation=user.affiliation if is_self else None,
                birth_year=user.birth_year if is_self else None,
                status=user.status,
                email=user.email if is_self else None,
                presence_token_count=presence_count if is_self else 0.0,
                care_token_count=care_count if is_self else 0.0,
                score=user.score or 0.0,
                level=user.level or 1,
                deep_link=links["deep_link"],
                universal_link=links["universal_link"],
                open_link=links["open_link"],
                interest_spaces=interest_spaces,
                interest_activities=interest_activities,
                role_participation_intention=role_participation_intention,
                interest_spaces_labels=await _profile_tag_labels(session, PROFILE_TAG_CATEGORY_INTEREST_SPACES, interest_spaces),
                interest_activities_labels=await _profile_tag_labels(session, PROFILE_TAG_CATEGORY_INTEREST_ACTIVITIES, interest_activities),
                role_participation_intention_labels=await _profile_tag_labels(session, PROFILE_TAG_CATEGORY_ROLE_PARTICIPATION, role_participation_intention),
                role_summary=role_summary,
                talents=talents_response,
                verified_talents=await _verified_talent_items(session, user_id=user.id),
                display_badges=display_badges,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"타 사용자 프로필 상세 조회 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


async def _upload_profile_photo(file: UploadFile, user_id: int) -> str:
    if file.content_type and file.content_type not in ALLOWED_PROFILE_PHOTO_TYPES:
        raise HTTPException(status_code=400, detail="프로필 사진 허용 형식: jpeg, png, webp, gif")
    body = await file.read()
    if len(body) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="파일 크기 10MB 이하")
    s3 = S3FileUtil()
    file_key = s3.generate_file_key(file.filename or "photo", "profile_photo", str(user_id))
    result = s3.upload_file_bytes(file_key, body, file.content_type or "image/jpeg")
    return result["url"]


async def _upload_qualification_file(file: UploadFile, user_id: int, index: int) -> str:
    if file.content_type and file.content_type not in ALLOWED_QUALIFICATION_TYPES:
        raise HTTPException(status_code=400, detail="자격 파일 허용 형식: jpeg, png, webp, pdf")
    body = await file.read()
    if len(body) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="파일 크기 10MB 이하")
    s3 = S3FileUtil()
    file_key = s3.generate_file_key(file.filename or f"qualification_{index}", "qualification", str(user_id))
    result = s3.upload_file_bytes(file_key, body, file.content_type or "application/octet-stream")
    return result["url"]


@router.post(
    "/me/profile",
    response_model=UserProfileDetailResponse,
    tags=["profile"],
    openapi_extra={
        "summary": "프로필 등록/수정",
        "description": "save_status=complete 저장 시 USER_INFO_PENDING 사용자를 ACTIVE로 전환하고 가입증명(scType=3)을 비동기로 요청한 뒤 발급 응답의 vcType을 저장합니다.",
    },
)
async def create_or_update_my_profile(
    data: str = Form(
        ...,
        description=(
            "JSON 문자열. save_status, real_name, nickname, location, brief_introduction, "
            "interest_spaces, interest_activities, role_participation_intention, talents 등"
        ),
    ),
    profile_photo: UploadFile | None = File(None, description="프로필 사진 파일 (선택). 보내면 이 URL로 저장됩니다."),
    qualification_files: List[UploadFile] = File(default=[], description="자격 증명 파일들 (선택). talents 항목의 qualification_file_index로 순서 매핑"),
    background_tasks: BackgroundTasks = None,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """프로필을 한 번에 저장·수정합니다. 폼 데이터는 data 필드에 JSON으로, 프로필 사진·자격 파일은 별도 파일 필드로 보냅니다. save_status: draft면 임시저장, complete면 완전 등록입니다. 재능 없이 complete 가능합니다. Authorization 필요."""
    try:
        try:
            request = UserProfileCreateRequest.model_validate(json.loads(data))
        except (ValidationError, json.JSONDecodeError) as exc:
            errors = exc.errors(include_input=False, include_context=False, include_url=False) if isinstance(exc, ValidationError) else []
            raise HTTPException(422, detail={
                "code": "INVALID_REQUEST", "content": "회원정보 입력을 확인해 주세요.", "detail": errors,
            }) from None
        user_id = user_data["user_id"]

        profile_image_url = request.profile_image
        if profile_photo and profile_photo.filename:
            profile_image_url = await _upload_profile_photo(profile_photo, user_id)

        qualification_urls: List[str] = []
        for i, qf in enumerate(qualification_files):
            if qf and qf.filename:
                qualification_urls.append(await _upload_qualification_file(qf, user_id, i))

        if request.talents:
            for item in request.talents:
                if item.qualification_file_index is not None and 0 <= item.qualification_file_index < len(qualification_urls):
                    url = qualification_urls[item.qualification_file_index]
                    details = list(item.talent_details) if item.talent_details else []
                    details.append({"type": "qualification", "url": url})
                    item.talent_details = details

        async for session in get_async_db():
            stmt = select(User).where(and_(User.id == user_id, User.deleted_at.is_(None)))
            result = await session.execute(stmt)
            user = result.scalar_one_or_none()
            if not user:
                raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

            profile_stmt = select(UserProfile).where(
                and_(UserProfile.user_id == user.id, UserProfile.deleted_at.is_(None))
            )
            profile_result = await session.execute(profile_stmt)
            profile = profile_result.scalar_one_or_none()

            if profile is None:
                profile = UserProfile(
                    user_id=user.id,
                    nickname=request.nickname,
                    location=request.location,
                    brief_introduction=request.brief_introduction,
                    profile_image=profile_image_url,
                    interest_spaces=request.interest_spaces,
                    interest_activities=request.interest_activities,
                    role_participation_intention=request.role_participation_intention,
                    status=request.save_status,
                )
                session.add(profile)
            else:
                if request.nickname is not None:
                    profile.nickname = request.nickname
                if request.location is not None:
                    profile.location = request.location
                if request.brief_introduction is not None:
                    profile.brief_introduction = request.brief_introduction
                if profile_image_url is not None:
                    profile.profile_image = profile_image_url
                if request.interest_spaces is not None:
                    profile.interest_spaces = request.interest_spaces
                if request.interest_activities is not None:
                    profile.interest_activities = request.interest_activities
                if request.role_participation_intention is not None:
                    profile.role_participation_intention = request.role_participation_intention
                profile.status = request.save_status

            if request.member_type is not None:
                user.member_type = request.member_type
            if request.real_name is not None:
                user.real_name = request.real_name.strip() or None
            if request.phone_number is not None:
                user.phone_number = request.phone_number
            if request.contact_email is not None and not (user.email or "").strip():
                user.contact_email = request.contact_email
            if request.nickname is not None:
                user.nickname = request.nickname
            if request.location is not None:
                user.region = request.location
            if request.brief_introduction is not None:
                user.introduce = request.brief_introduction
            if profile_image_url is not None:
                user.profile_image = profile_image_url

            if request.talents is not None:
                await session.execute(delete(UserTalent).where(UserTalent.user_id == user.id))
                seen_talent_ids = set()
                for item in request.talents:
                    if item.talent_id in seen_talent_ids:
                        continue
                    seen_talent_ids.add(item.talent_id)
                    talent_row = (await session.execute(select(Talent).where(Talent.id == item.talent_id))).scalar_one_or_none()
                    if not talent_row:
                        raise HTTPException(status_code=404, detail=f"재능 ID {item.talent_id}를 찾을 수 없습니다.")
                    session.add(
                        UserTalent(
                            user_id=user.id,
                            talent_id=item.talent_id,
                            proficiency_level=item.proficiency_level,
                            notes=item.notes,
                            talent_details=item.talent_details,
                        )
                    )

            should_issue_did = False
            if request.save_status == "complete":
                if user.status == UserStatus.USER_INFO_PENDING:
                    await assert_signup_consents(session, int(user.id), request.age_over_14_confirmed)
                    require_contact_profile(user)
                    user.status = UserStatus.ACTIVE
                    should_issue_did = True
                elif user.status == UserStatus.ACTIVE and not user.did_id:
                    should_issue_did = True

            await session.commit()
            await session.refresh(user)
            await session.refresh(profile)

            if should_issue_did and background_tasks is not None:
                background_tasks.add_task(issue_signup_membership_proof, user.id)

            presence_stmt = select(func.coalesce(func.sum(Token.amount), 0)).where(
                and_(Token.user_id == user.id, Token.token_type == TokenType.PRESENCE)
            )
            care_stmt = select(func.coalesce(func.sum(Token.amount), 0)).where(
                and_(Token.user_id == user.id, Token.token_type == TokenType.CARE)
            )
            presence_count = float((await session.execute(presence_stmt)).scalar())
            care_count = float((await session.execute(care_stmt)).scalar())

            ut_stmt = (
                select(UserTalent)
                .options(selectinload(UserTalent.talent))
                .where(and_(UserTalent.user_id == user.id, UserTalent.deleted_at.is_(None)))
            )
            ut_result = await session.execute(ut_stmt)
            user_talents = ut_result.scalars().all()
            verification_map = await _latest_talent_verification_map(session, user_id=user.id, user_talents=user_talents)
            talents_response = [_user_talent_response(ut, verification_map.get(int(ut.id))) for ut in user_talents]
            role_summary = await _build_user_role_summary(session, user.id)
            interest_spaces = profile.interest_spaces
            interest_activities = profile.interest_activities
            role_participation_intention = profile.role_participation_intention
            display_badges = await _build_profile_badges(session, user.id)
            links = user_profile_link_pair(user.id)

            return UserProfileDetailResponse(
                id=user.id,
                did_id=user.did_id,
                member_type=user.member_type or "GENERAL",
                real_name=user.real_name,
                phone_number=user.phone_number,
                contact_email=user.email or user.contact_email,
                nickname=profile.nickname,
                location=profile.location,
                brief_introduction=profile.brief_introduction,
                profile_image=profile.profile_image,
                profile_status=profile.status,
                affiliation=user.affiliation,
                birth_year=user.birth_year,
                status=user.status,
                email=user.email,
                presence_token_count=presence_count,
                care_token_count=care_count,
                score=user.score or 0.0,
                level=user.level or 1,
                deep_link=links["deep_link"],
                universal_link=links["universal_link"],
                open_link=links["open_link"],
                interest_spaces=interest_spaces,
                interest_activities=interest_activities,
                role_participation_intention=role_participation_intention,
                interest_spaces_labels=await _profile_tag_labels(session, PROFILE_TAG_CATEGORY_INTEREST_SPACES, interest_spaces),
                interest_activities_labels=await _profile_tag_labels(session, PROFILE_TAG_CATEGORY_INTEREST_ACTIVITIES, interest_activities),
                role_participation_intention_labels=await _profile_tag_labels(session, PROFILE_TAG_CATEGORY_ROLE_PARTICIPATION, role_participation_intention),
                role_summary=role_summary,
                talents=talents_response,
                verified_talents=await _verified_talent_items(session, user_id=user.id),
                display_badges=display_badges,
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"프로필 저장 중 오류: {e}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.get(
    "/me/talents",
    response_model=List[UserTalentResponse],
    tags=["talents"],
    deprecated=True,
    openapi_extra={"summary": "내 재능 목록 조회 (Deprecated)", "deprecated": True},
)
async def get_my_talents(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """내가 등록한 재능 목록을 조회합니다. 각 재능의 이름·카테고리·숙련도·메모·상세(talent_details)가 포함됩니다. Authorization 필요."""
    try:
        async for session in get_async_db():
            stmt = select(UserTalent).options(selectinload(UserTalent.talent)).where(
                and_(UserTalent.user_id == user_data["user_id"], UserTalent.deleted_at.is_(None))
            )
            result = await session.execute(stmt)
            user_talents = result.scalars().all()
            verification_map = await _latest_talent_verification_map(session, user_id=user_data["user_id"], user_talents=user_talents)
            return [_user_talent_response(ut, verification_map.get(int(ut.id))) for ut in user_talents]

    except Exception as e:
        logger.error(f"재능 목록 조회 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.post(
    "/me/talents",
    response_model=UserTalentResponse,
    tags=["talents"],
    deprecated=True,
    openapi_extra={"summary": "재능 추가 (Deprecated)", "deprecated": True},
)
async def add_my_talent(
    request: UserTalentCreateRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """재능 목록에서 선택한 재능(talent_id)을 내 재능으로 추가합니다. 숙련도·메모는 선택 입력입니다. Authorization 필요."""
    try:
        async for session in get_async_db():
            talent_stmt = select(Talent).where(Talent.id == request.talent_id)
            talent_result = await session.execute(talent_stmt)
            talent = talent_result.scalar_one_or_none()

            if not talent:
                raise HTTPException(status_code=404, detail="재능을 찾을 수 없습니다.")

            existing_stmt = select(UserTalent).where(and_(UserTalent.user_id == user_data["user_id"], UserTalent.talent_id == request.talent_id))
            existing_result = await session.execute(existing_stmt)
            existing_talent = existing_result.scalar_one_or_none()

            if existing_talent:
                raise HTTPException(status_code=400, detail="이미 추가된 재능입니다.")

            user_talent = UserTalent(
                user_id=user_data["user_id"],
                talent_id=request.talent_id,
                proficiency_level=request.proficiency_level,
                notes=request.notes,
            )

            session.add(user_talent)
            await session.commit()
            await session.refresh(user_talent)
            user_talent.talent = talent

            return _user_talent_response(user_talent)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"재능 추가 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.put(
    "/me/talents/{talent_id}",
    response_model=UserTalentResponse,
    tags=["talents"],
    deprecated=True,
    openapi_extra={"summary": "재능 수정 (Deprecated)", "deprecated": True},
)
async def update_my_talent(
    talent_id: int,
    request: UserTalentUpdateRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """이미 등록한 재능의 숙련도·메모를 수정합니다. talent_id는 재능 마스터 ID(내 재능 목록 조회 응답의 talent.id)입니다. Authorization 필요."""
    try:
        async for session in get_async_db():
            stmt = (
                select(UserTalent)
                .options(selectinload(UserTalent.talent))
                .where(and_(UserTalent.user_id == user_data["user_id"], UserTalent.talent_id == talent_id))
            )
            result = await session.execute(stmt)
            user_talent = result.scalar_one_or_none()

            if not user_talent:
                raise HTTPException(status_code=404, detail="사용자 재능을 찾을 수 없습니다.")

            if request.proficiency_level is not None:
                user_talent.proficiency_level = request.proficiency_level
            if request.notes is not None:
                user_talent.notes = request.notes

            await session.commit()
            await session.refresh(user_talent)

            verification_map = await _latest_talent_verification_map(session, user_id=user_data["user_id"], user_talents=[user_talent])
            return _user_talent_response(user_talent, verification_map.get(int(user_talent.id)))

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"재능 수정 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.delete(
    "/me/talents/{talent_id}",
    tags=["talents"],
    deprecated=True,
    openapi_extra={"summary": "재능 삭제 (Deprecated)", "deprecated": True},
)
async def delete_my_talent(
    talent_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """내 재능 목록에서 해당 재능을 제거합니다. talent_id는 재능 마스터 ID입니다. Authorization 필요."""
    try:
        async for session in get_async_db():
            stmt = delete(UserTalent).where(and_(UserTalent.user_id == user_data["user_id"], UserTalent.talent_id == talent_id))
            result = await session.execute(stmt)

            if result.rowcount == 0:
                raise HTTPException(status_code=404, detail="사용자 재능을 찾을 수 없습니다.")

            await session.commit()

            return {"message": "재능이 삭제되었습니다."}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"재능 삭제 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.delete(
    "/me",
    tags=["user"],
    openapi_extra={
        "summary": "회원 비활성화(탈퇴)",
        "description": "로그인한 사용자 계정을 비활성화하고, 저장된 가입증명 vcType 기준으로 폐기를 비동기로 요청합니다.",
    },
)
async def deactivate_account(
    background_tasks: BackgroundTasks,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """로그인한 사용자 계정을 비활성화(탈퇴)합니다. 호출 후 해당 토큰으로는 API 사용이 불가합니다. Authorization 필요."""
    try:
        async for session in get_async_db():
            stmt = select(User).where(and_(User.id == user_data["user_id"], User.deleted_at.is_(None)))
            result = await session.execute(stmt)
            user = result.scalar_one_or_none()

            if not user:
                raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

            # Soft delete: deleted_at에 현재 시간 설정
            user.deleted_at = datetime.utcnow()

            await session.commit()

            background_tasks.add_task(revoke_signup_membership_proof, user.id, "user_deactivated")

            logger.info(f"User {user.id} deactivated at {user.deleted_at}")

            return {"message": "계정이 성공적으로 탈퇴되었습니다."}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"계정 탈퇴 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")
