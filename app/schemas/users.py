from pydantic import BaseModel, Field, EmailStr, field_validator, model_validator, validator
import re
from typing import Optional, List, Any, Literal
from datetime import datetime

from app.utils.enum_util import BaseEnum


class UserStatus(BaseEnum):
    EMAIL_PENDING = "EMAIL_PENDING"
    USER_INFO_PENDING = "USER_INFO_PENDING"
    ACTIVE = "ACTIVE"
    BLOCKED = "BLOCKED"


class UserRoleSummary(BaseModel):
    """내정보 조회 시 함께 내려가는 역할성 요약"""

    is_space_manager: bool = Field(False, description="내가 등록한 공간이 1개 이상 있는지 여부")
    is_event_host: bool = Field(False, description="내가 제안/개최한 이벤트가 1개 이상 있는지 여부")
    is_peer_group_creator: bool = Field(False, description="내가 생성한 피어그룹이 1개 이상 있는지 여부")
    is_peer_group_admin: bool = Field(False, description="내가 ADMIN 또는 LEADER 역할로 속한 피어그룹이 있는지 여부")
    is_peer_group_member: bool = Field(False, description="내가 ACTIVE 상태 멤버로 속한 피어그룹이 있는지 여부")
    owned_space_count: int = Field(0, description="내가 등록한 공간 수")
    hosted_event_count: int = Field(0, description="내가 제안/개최한 이벤트 수")
    created_peer_group_count: int = Field(0, description="내가 생성한 피어그룹 수")
    joined_peer_group_count: int = Field(0, description="내가 ACTIVE 상태로 참여 중인 피어그룹 수")
    active_role_codes: List[str] = Field(default_factory=list, description="현재 사용자에게 적용되는 역할성 코드 목록")
    active_roles: List[str] = Field(default_factory=list, description="현재 사용자에게 적용되는 역할성 한글 라벨 목록")
    access_tier: str = Field(
        "TIER_1",
        description="정책 2.2.4 Access Tier. TIER_1(기본 참여) | TIER_2(협력 참여) | TIER_3(공동 운영)",
    )
    access_tier_label: str = Field(
        "기본 참여",
        description="Access Tier 한글 라벨",
    )
    allowed_action_codes: List[str] = Field(
        default_factory=list,
        description=(
            "현재 Access Tier에서 가능한 행동 코드 목록. "
            "예: event_propose, event_join, issue_report, peer_opinion_submit, evidence_submit, "
            "light_review_feedback, peer_group_manage, rule_review_decide, event_runtime_operate"
        ),
    )
    allowed_actions: List[str] = Field(default_factory=list, description="현재 Access Tier에서 가능한 행동 한글 라벨 목록")


class User(BaseModel):
    did_id: Optional[str]
    real_name: Optional[str] = Field(None, description="회원가입 시 수집한 실명")
    nickname: Optional[str]
    region: Optional[str]
    affiliation: Optional[str]
    introduce: Optional[str]
    status: UserStatus

    email: Optional[str]
    login_methods: List[str] = Field(
        default_factory=list,
        description="연결된 로그인 수단. EMAIL | KAKAO | NAVER | GOOGLE | APPLE. 외부 계정 식별자는 포함하지 않습니다.",
    )


class SendVerificationEmailRequest(BaseModel):
    """이메일 인증 코드 발송 의도"""

    request_type: str = Field(..., description="인증 종류", examples=["SIGNUP_USER", "SIGNIN_USER"])
    email: EmailStr = Field(..., description="인증할 이메일 주소", examples=["user@example.com"])
    real_name: Optional[str] = Field(None, description="회원가입 시 수집할 실명. SIGNUP_USER 요청에서 사용합니다.", max_length=100)

    @validator("email")
    def validate_email_format(cls, v):
        from app.utils.validation_util import ValidationUtil

        if not ValidationUtil.is_valid_email(str(v)):
            raise ValueError("올바른 이메일 형식이 아닙니다")
        return v


class ValidateVerificationCodeRequest(BaseModel):
    """인증 코드 검증 의도"""

    request_type: str = Field(..., description="인증 종류", examples=["SIGNUP_USER", "SIGNIN_USER"])
    email: EmailStr = Field(..., description="인증할 이메일 주소", examples=["user@example.com"])
    code: str = Field(..., description="6자리 숫자 인증 코드", examples=["123456"], min_length=6, max_length=6, pattern=r"^\d{6}$")

    @validator("email")
    def validate_email_format(cls, v):
        from app.utils.validation_util import ValidationUtil

        if not ValidationUtil.is_valid_email(str(v)):
            raise ValueError("올바른 이메일 형식이 아닙니다")
        return v


class SendVerificationEmailResponse(BaseModel):
    """이메일 인증 코드 발송 응답"""

    success: bool
    error: Optional[str] = None
    message: Optional[str] = Field(None, description="응답 메시지", examples=["인증코드가 발송되었습니다"])
    intent_type: str = "SEND_VERIFICATION_EMAIL"
    user_status: Optional[str] = Field(None, description="사용자 상태", examples=["EMAIL_PENDING"])
    expires_in: Optional[int] = Field(None, description="만료까지 남은 시간(초)", examples=[300])


class ValidateVerificationCodeResponse(BaseModel):
    terms_status_endpoint: str = "/api/terms/me/status"
    activity_access_endpoint: str = "/api/moderation/me/access"
    """인증 코드 검증 응답"""

    success: bool
    error: Optional[str] = None
    message: Optional[str] = Field(None, description="응답 메시지", examples=["로그인이 완료되었습니다."])
    intent_type: str = "VALIDATE_VERIFICATION_CODE"
    verified: bool = Field(False, description="검증 성공 여부")
    user_status: Optional[str] = Field(None, description="사용자 상태", examples=["USER_INFO_PENDING", "EMAIL_PENDING"])
    token: Optional[dict] = None
    did_verification_warning: Optional[str] = Field(
        None,
        description="로그인 중 가입증명 외부 검증이 일시 실패했을 때의 경고 코드",
        examples=["DID_VERIFICATION_TIMEOUT_BYPASSED"],
    )


class KakaoLoginRequest(BaseModel):
    """카카오 웹 OAuth 인가 코드 또는 네이티브 SDK access token 로그인 요청."""

    authorization_code: Optional[str] = Field(
        None,
        min_length=1,
        max_length=4096,
        description="카카오 인가 서버가 redirect URI에 전달한 authorization code",
    )
    access_token: Optional[str] = Field(
        None,
        min_length=1,
        max_length=8192,
        description="카카오 네이티브 SDK가 발급한 access token. 서버는 사용자 정보 조회에만 사용하고 저장하지 않습니다.",
    )
    redirect_uri: Optional[str] = Field(
        None,
        max_length=1000,
        description="카카오 인가 요청에 사용한 redirect URI. 설정값과 정확히 같아야 하며, 생략하면 서버 설정값을 사용합니다.",
    )

    @validator("access_token")
    def validate_single_login_credential(cls, access_token, values):
        authorization_code = values.get("authorization_code")
        if authorization_code and access_token:
            raise ValueError("authorization_code와 access_token 중 하나만 전달해야 합니다.")
        return access_token

    @validator("redirect_uri")
    def validate_login_credential_present(cls, redirect_uri, values):
        if not values.get("authorization_code") and not values.get("access_token"):
            raise ValueError("authorization_code 또는 access_token이 필요합니다.")
        return redirect_uri

    @model_validator(mode="after")
    def validate_login_credential(self):
        if not self.authorization_code and not self.access_token:
            raise ValueError("authorization_code 또는 access_token이 필요합니다.")
        if self.authorization_code and self.access_token:
            raise ValueError("authorization_code와 access_token 중 하나만 전달해야 합니다.")
        return self


class KakaoLoginResponse(BaseModel):
    terms_status_endpoint: str = Field("/api/terms/me/status",description="로그인 직후·앱 재진입 시 필수 동의 확인")
    activity_access_endpoint: str = "/api/moderation/me/access"
    """카카오 로그인 응답. 기존 JWT와 DID 가입증명 검증 정책을 사용합니다."""

    success: bool
    error: Optional[str] = None
    message: Optional[str] = None
    intent_type: str = "KAKAO_LOGIN"
    user_status: Optional[UserStatus] = None
    token: Optional[dict] = None
    is_new_user: bool = Field(False, description="카카오 로그인으로 새 사용자 계정을 만든 경우 true")
    profile_completion_required: bool = Field(
        False,
        description="true면 PUT /api/users/me 등 기존 프로필 완료 절차를 진행해야 합니다.",
    )
    did_verification_warning: Optional[str] = Field(
        None,
        description="ACTIVE 사용자의 가입증명 외부 검증이 일시 실패했지만 timeout 정책으로 로그인한 경우의 경고 코드",
    )


class NaverLoginRequest(BaseModel):
    """네이버 웹 OAuth 인가 코드 또는 네이티브 SDK access token 로그인 요청."""

    authorization_code: Optional[str] = Field(
        None,
        min_length=1,
        max_length=4096,
        description="네이버 callback query parameter의 authorization code",
    )
    access_token: Optional[str] = Field(
        None,
        min_length=1,
        max_length=8192,
        description="네이버 네이티브 SDK가 발급한 access token. 서버는 사용자 정보 조회에만 사용하고 저장하지 않습니다.",
    )
    state: Optional[str] = Field(
        None,
        min_length=1,
        max_length=4096,
        description="웹 authorization_code 방식에서만 필요한 CSRF state 값",
    )
    redirect_uri: Optional[str] = Field(
        None,
        max_length=1000,
        description="네이버 인가 요청에 사용한 callback URL. 설정값과 정확히 같아야 합니다.",
    )

    @model_validator(mode="after")
    def validate_login_credential(self):
        if not self.authorization_code and not self.access_token:
            raise ValueError("authorization_code 또는 access_token이 필요합니다.")
        if self.authorization_code and self.access_token:
            raise ValueError("authorization_code와 access_token 중 하나만 전달해야 합니다.")
        if self.authorization_code and not self.state:
            raise ValueError("authorization_code 방식에서는 state가 필요합니다.")
        return self


class NaverLoginResponse(KakaoLoginResponse):
    """네이버 로그인 응답. 기존 JWT와 DID 가입증명 검증 정책을 사용합니다."""

    intent_type: str = "NAVER_LOGIN"


class GoogleLoginRequest(BaseModel):
    """Google 웹 OAuth 인가 코드 또는 네이티브 SDK access token 로그인 요청."""

    authorization_code: Optional[str] = Field(
        None,
        min_length=1,
        max_length=4096,
        description="Google redirect URI query parameter의 authorization code",
    )
    access_token: Optional[str] = Field(
        None,
        min_length=1,
        max_length=8192,
        description="Google 네이티브 SDK가 발급한 access token. 서버는 사용자 정보 조회에만 사용하고 저장하지 않습니다.",
    )
    redirect_uri: Optional[str] = Field(
        None,
        max_length=1000,
        description="Google 인가 요청에 사용한 redirect URI. 설정값과 정확히 같아야 합니다.",
    )
    code_verifier: Optional[str] = Field(
        None,
        min_length=43,
        max_length=128,
        description="FE가 PKCE로 Google authorization request를 보냈을 때 사용한 code_verifier",
    )

    @model_validator(mode="after")
    def validate_login_credential(self):
        if not self.authorization_code and not self.access_token:
            raise ValueError("authorization_code 또는 access_token이 필요합니다.")
        if self.authorization_code and self.access_token:
            raise ValueError("authorization_code와 access_token 중 하나만 전달해야 합니다.")
        return self


class GoogleLoginResponse(KakaoLoginResponse):
    """Google 로그인 응답. 기존 JWT와 DID 가입증명 검증 정책을 사용합니다."""

    intent_type: str = "GOOGLE_LOGIN"


class AppleLoginRequest(BaseModel):
    """Apple 네이티브 로그인에서 받은 signed identity token 요청."""

    identity_token: str = Field(
        ...,
        min_length=1,
        max_length=8192,
        description="Apple Sign in이 발급한 signed identity token(JWT). 서버는 서명 및 claims 검증에만 사용하고 저장하지 않습니다.",
    )
    nonce: Optional[str] = Field(
        None,
        min_length=1,
        max_length=1024,
        description="FE가 Apple Sign in 요청에 사용한 nonce. 전달하면 identity token의 nonce claim과 검증합니다.",
    )


class AppleLoginResponse(KakaoLoginResponse):
    """Apple 로그인 응답. 기존 JWT와 DID 가입증명 검증 정책을 사용합니다."""

    intent_type: str = "APPLE_LOGIN"


class TokenRefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=1, max_length=8192, repr=False,
        description="DML 로그인 응답의 token.refresh. 외부 SNS access token이나 DML access 토큰은 사용할 수 없습니다.")


class TokenRefreshResponse(BaseModel):
    success: bool = True
    token: dict[str, str] = Field(..., description="access는 새 토큰, refresh는 기존 토큰 그대로 반환합니다. 갱신은 refresh 만료일을 연장하지 않습니다.")
    token_type: Literal["Bearer"] = "Bearer"
    access_expires_in: int = Field(..., description="새 access 토큰의 남은 유효기간(초). 최대 30일이며 refresh 만료일을 넘지 않습니다.")
    refresh_expires_in: int = Field(..., description="기존 refresh 토큰의 남은 유효기간(초)")


class LogoutRequest(BaseModel):
    """로그아웃 시 서버 측에서 정리할 기기 정보를 전달합니다."""

    fcm_token: Optional[str] = Field(None, description="현재 기기의 FCM registration token")
    device_id: Optional[str] = Field(None, description="앱에서 관리하는 현재 기기 식별자")
    deactivate_all_devices: bool = Field(
        False,
        description="true면 현재 사용자에게 등록된 모든 푸시 토큰을 비활성화합니다. false면 fcm_token/device_id 매칭 토큰만 비활성화합니다.",
    )
    reason: Optional[Literal["USER_REQUEST", "AUTHENTICATION_FAILED", "TOKEN_EXPIRED", "LOCAL_CREDENTIALS_MISSING", "OTHER"]] = Field(
        None, description="앱에서 로그아웃을 실행한 사유. 미전달 시 원인 미상으로 기록합니다."
    )


class LogoutResponse(BaseModel):
    success: bool = True
    message: str = Field("로그아웃 처리되었습니다.", description="로그아웃 처리 결과 메시지")
    deactivated_push_token_count: int = Field(0, description="비활성화된 푸시 토큰 수")
    push_token_scope: str = Field(..., description="deactivated_all | matched_device | none")
    access_token_revoked: bool = Field(False, description="현재 JWT 구조는 stateless라 서버 즉시 폐기 미지원")
    refresh_token_revoked: bool = Field(False, description="현재 refresh JWT 구조는 stateless라 서버 즉시 폐기 미지원")
    did_revoked: bool = Field(False, description="DID/VC는 로그아웃 대상이 아니므로 폐기하지 않습니다.")


class UserProfileResponse(BaseModel):
    """사용자 프로필 조회 응답"""

    member_type: Literal["GENERAL", "BUSINESS"] = "GENERAL"
    id: int
    did_id: Optional[str]
    phone_number: Optional[str] = None
    contact_email: Optional[str] = None
    real_name: Optional[str] = Field(None, description="회원가입 시 수집한 실명")
    nickname: Optional[str]
    region: Optional[str]
    affiliation: Optional[str]
    introduce: Optional[str]
    birth_year: Optional[int]
    status: UserStatus
    email: Optional[str]
    login_methods: List[str] = Field(
        default_factory=list,
        description="연결된 로그인 수단. EMAIL | KAKAO | NAVER | GOOGLE | APPLE. 외부 계정 식별자는 포함하지 않습니다.",
    )
    profile_image: Optional[str] = Field(None, description="프로필 이미지 URL")
    presence_token_count: float = Field(0.0, description="참여 토큰 총 누적값")
    care_token_count: float = Field(0.0, description="케어 토큰 총 누적값")
    score: float = Field(0.0, description="유저 신뢰 점수")
    level: int = Field(1, description="유저 레벨")
    role_summary: Optional["UserRoleSummary"] = Field(
        None,
        description="실제 권한이 아닌 역할성 요약 정보. 공간관리자/이벤트개최자/피어그룹 참여 여부 등을 FE가 프로필에서 표시할 때 사용합니다.",
    )


class ContactProfileFields(BaseModel):
    phone_number: Optional[str] = Field(None, max_length=30, description="휴대전화 번호. 문자 인증 없이 형식만 검사합니다.")
    contact_email: Optional[EmailStr] = Field(None, description="로그인 이메일이 없는 계정의 연락용 이메일")

    @field_validator("phone_number")
    @classmethod
    def normalize_phone(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = re.sub(r"[ ()-]", "", value.strip())
        if re.fullmatch(r"(?:01[016789][0-9]{7,8}|\+[1-9][0-9]{7,14})", cleaned) is None:
            raise ValueError("휴대전화 번호 형식이 올바르지 않습니다.")
        return cleaned


class UserProfileUpdateRequest(ContactProfileFields):
    complete_signup: bool = Field(False, description="필수 동의 후 가입 완료를 명시적으로 요청")
    age_over_14_confirmed: Optional[bool] = None
    """사용자 프로필 수정 요청"""

    member_type: Optional[Literal["GENERAL", "BUSINESS"]] = None
    real_name: Optional[str] = Field(None, description="실명", max_length=100)
    nickname: Optional[str] = Field(None, description="닉네임", max_length=50)
    region: Optional[str] = Field(None, description="지역", max_length=100)
    affiliation: Optional[str] = Field(None, description="소속", max_length=100)
    introduce: Optional[str] = Field(None, description="자기소개", max_length=500)
    birth_year: Optional[int] = Field(None, description="출생 연도", ge=1900, le=2100)
    profile_image: Optional[str] = Field(None, description="프로필 이미지 URL", max_length=500)


class ProfileTalentItemRequest(BaseModel):
    """프로필에 등록할 재능 한 건. qualification_file_index로 업로드한 자격 파일과 매핑합니다."""

    talent_id: int = Field(..., description="재능 ID (재능 목록 API에서 조회한 id)")
    proficiency_level: Optional[str] = Field(None, description="숙련도 (예: 초급, 중급, 고급)", max_length=50)
    notes: Optional[str] = Field(None, description="메모", max_length=500)
    talent_details: Optional[List[Any]] = Field(
        None,
        description="재능별 상세 입력값 배열 (실무기술, 전문지식, 희망분야 등 화면에서 입력한 값)",
    )
    qualification_file_index: Optional[int] = Field(
        None,
        description="qualification_files 배열에서 이 재능에 넣을 파일의 순서(0부터). 없으면 생략",
    )


class UserProfileCreateRequest(ContactProfileFields):
    age_over_14_confirmed: Optional[bool] = None
    """프로필 등록/수정 시 보낼 데이터. save_status로 임시저장(draft) 또는 완전 등록(complete)을 선택합니다."""

    save_status: Literal["draft", "complete"] = Field("draft", description="draft: 임시저장 | complete: 완전 등록")

    member_type: Optional[Literal["GENERAL", "BUSINESS"]] = None
    real_name: Optional[str] = Field(None, description="회원가입 시 수집한 실명", max_length=100)
    nickname: Optional[str] = Field(None, description="닉네임", max_length=50)
    location: Optional[str] = Field(None, description="위치(지역)", max_length=200)
    brief_introduction: Optional[str] = Field(None, description="간략한 자기소개", max_length=1000)
    profile_image: Optional[str] = Field(None, description="프로필 이미지 URL. 프로필 사진 파일을 함께 보내면 파일이 우선 적용됩니다.", max_length=500)

    interest_spaces: Optional[List[str]] = Field(None, description="관심공간 태그 ID 목록 (profile-tag-options의 interest_spaces id)")
    interest_activities: Optional[List[str]] = Field(None, description="희망활동 태그 ID 목록 (profile-tag-options의 interest_activities id)")
    role_participation_intention: Optional[List[str]] = Field(None, description="역할 참여 의사 태그 ID 목록 (profile-tag-options의 role_participation_intention id)")

    talents: Optional[List[ProfileTalentItemRequest]] = Field(None, description="등록할 재능 목록. 보내면 기존 재능이 이 목록으로 통째로 교체됩니다. 재능 없이 등록 가능.")


class UserProfileDetailResponse(BaseModel):
    """프로필 상세 한 번에 조회 시 받는 응답. 기본정보·희망활동·재능 목록이 포함됩니다."""

    member_type: Literal["GENERAL", "BUSINESS"] = "GENERAL"
    id: int
    did_id: Optional[str] = None
    phone_number: Optional[str] = None
    contact_email: Optional[str] = None
    real_name: Optional[str] = Field(None, description="회원가입 시 수집한 실명")
    nickname: Optional[str] = None
    location: Optional[str] = None
    brief_introduction: Optional[str] = None
    profile_image: Optional[str] = None
    profile_status: Optional[str] = Field(None, description="draft: 임시저장 | complete: 완전 등록")
    affiliation: Optional[str] = None
    birth_year: Optional[int] = None
    status: UserStatus
    email: Optional[str] = None
    presence_token_count: float = 0.0
    care_token_count: float = 0.0
    score: float = 0.0
    level: int = 1
    deep_link: Optional[str] = Field(None, description="앱 커스텀 스킴 링크. 예: wesharing://profile/{user_id}")
    universal_link: Optional[str] = Field(None, description="Universal/App Link 웹 링크. 예: https://wesharing.co.kr/profile/{user_id}")
    open_link: Optional[str] = Field(None, description="브라우저/카카오톡 fallback용 앱 열기 링크. 예: https://wesharing.co.kr/open/profile/{user_id}")

    interest_spaces: Optional[List[str]] = None
    interest_activities: Optional[List[str]] = None
    role_participation_intention: Optional[List[str]] = None
    interest_spaces_labels: List[str] = Field(default_factory=list, description="관심공간 한글 표시값. interest_spaces 원본값을 FE 표시용으로 변환한 목록")
    interest_activities_labels: List[str] = Field(default_factory=list, description="희망활동 한글 표시값. interest_activities 원본값을 FE 표시용으로 변환한 목록")
    role_participation_intention_labels: List[str] = Field(
        default_factory=list,
        description="역할 참여 의사 한글 표시값. role_participation_intention 원본값을 FE 표시용으로 변환한 목록",
    )
    role_summary: Optional["UserRoleSummary"] = Field(
        None,
        description="실제 권한이 아닌 역할성 요약 정보. 공간관리자/이벤트개최자/피어그룹 참여 여부 등을 FE가 프로필에서 표시할 때 사용합니다.",
    )

    talents: Optional[List["UserTalentResponse"]] = Field(None, description="등록된 재능 목록")
    verified_talents: List["UserVerifiedTalentItem"] = Field(
        default_factory=list,
        description="재능 검증 완료시 프로필에 기재할 항목. user_talents에 연결되지 않은 직접 입력 검증 재능도 포함합니다.",
    )
    display_badges: List["ProfileBadgeItem"] = Field(default_factory=list, description="프로필에 표시하도록 설정된 획득 배지 목록")


class TalentResponse(BaseModel):
    """재능 정보 응답"""

    id: int
    custom_id: str
    talent_type: str
    category_name: Optional[str]
    name: str
    surface_tags: Optional[list] = None
    essence_tags: Optional[list] = None
    notes: Optional[str]


class UserTalentVerificationSummary(BaseModel):
    """프로필 재능 항목에 붙는 검증 요약."""

    verification_request_id: int = Field(..., description="최신 재능 검증 요청 ID")
    verification_type: str = Field(..., description="OFFICIAL | RELATION_BASED")
    verification_type_label: str = Field(..., description="검증 유형 표시값")
    status: str = Field(..., description="REQUESTED | IN_REVIEW | APPROVED | REJECTED | CANCELLED | EXPIRED")
    status_label: str = Field(..., description="검증 상태 표시값")
    verified_at: Optional[datetime] = Field(None, description="검증 완료 시각. APPROVED가 아니면 null")
    display_on_profile: bool = Field(False, description="프로필에 검증 완료 재능으로 표시할지 여부. 현재 APPROVED면 true")


class UserVerifiedTalentItem(BaseModel):
    """검증 완료되어 프로필에 표시할 수 있는 재능 항목."""

    verification_request_id: int = Field(..., description="재능 검증 요청 ID")
    user_talent_id: Optional[int] = Field(None, description="연결된 user_talents.id. 직접 입력 재능이면 null")
    talent_id: Optional[int] = Field(None, description="연결된 talents.id. 직접 입력 재능이면 null")
    talent_name: str = Field(..., description="검증 완료된 재능명")
    talent_category: Optional[str] = Field(None, description="검증 요청에 저장된 재능 카테고리")
    verification_type: str = Field(..., description="OFFICIAL | RELATION_BASED")
    verification_type_label: str = Field(..., description="검증 유형 표시값")
    verified_at: Optional[datetime] = Field(None, description="검증 완료 시각")
    display_on_profile: bool = Field(True, description="프로필에 기재할 검증 완료 재능 여부")


class UserTalentResponse(BaseModel):
    """등록한 재능 한 건. talent_details는 해당 재능의 상세 입력값 배열입니다."""

    id: int
    talent: TalentResponse
    proficiency_level: Optional[str] = None
    notes: Optional[str] = None
    talent_details: Optional[List[Any]] = Field(None, description="재능별 상세 입력값 배열")
    verification: Optional[UserTalentVerificationSummary] = Field(None, description="이 재능의 최신 검증 요약. 검증 요청이 없으면 null")
    verification_status: Optional[str] = Field(None, description="FE 편의용 검증 상태 alias. verification.status와 동일")
    is_verified: bool = Field(False, description="검증 완료 여부. verification_status=APPROVED이면 true")
    verified_at: Optional[datetime] = Field(None, description="FE 편의용 검증 완료 시각 alias")
    display_on_profile: bool = Field(False, description="재능 검증 완료시 프로필에 기재 여부")


class UserTalentCreateRequest(BaseModel):
    """재능 추가 시 보낼 요청. talent_id는 재능 목록에서 선택한 재능의 ID입니다."""

    talent_id: int = Field(..., description="추가할 재능 ID")
    proficiency_level: Optional[str] = Field(None, description="숙련도", max_length=50)
    notes: Optional[str] = Field(None, description="메모", max_length=500)


class UserTalentUpdateRequest(BaseModel):
    """사용자 재능 수정 요청"""

    proficiency_level: Optional[str] = Field(None, description="숙련도", max_length=50)
    notes: Optional[str] = Field(None, description="메모", max_length=500)


class ProfileBadgeItem(BaseModel):
    """프로필에 표시하도록 설정된 배지."""

    user_badge_id: int
    badge_id: int
    badge_code: str
    badge_name: str
    category: Optional[str] = None
    image: Optional[str] = None
    earned_at: Optional[str] = None


class ProfileTagItem(BaseModel):
    """B4 프로필 태그 한 건 (FE 옵션용)."""

    id: int
    category: str
    label: str
    sort_order: int


class ProfileTagOptionsResponse(BaseModel):
    """B4 희망활동 태그 옵션. FE에서 프로필 입력 시 선택지로 사용. 추후 관리자에서 태그 관리."""

    interest_spaces: List[ProfileTagItem] = Field(default_factory=list, description="관심공간")
    interest_activities: List[ProfileTagItem] = Field(default_factory=list, description="희망활동")
    role_participation_intention: List[ProfileTagItem] = Field(default_factory=list, description="역할 참여 의사")


class UserRecentActivityItem(BaseModel):
    """마이페이지 최근 활동 한 줄."""

    type: Literal["event_proposed", "event_joined", "space_created", "peer_group_joined"] = Field(..., description="활동 유형")
    title: str = Field(..., description="FE 표시용 활동 제목")
    occurred_at: Optional[str] = Field(None, description="활동 발생 시각 ISO 문자열")
    target_id: Optional[int] = Field(None, description="관련 리소스 ID")


class UserFavoriteSpaceItem(BaseModel):
    """마이페이지 참여/관심 공간 카드."""

    space_id: int
    space_code: str
    name: str
    address: Optional[str] = None
    thumbnail_url: Optional[str] = None
    last_event_title: Optional[str] = None


class UserMypageSummaryResponse(BaseModel):
    """MYPAGE-01에서 필요한 사용자 요약/역할/최근 활동 응답."""

    following_count: int = Field(0, description="팔로잉 수. 팔로우 모델 도입 전까지 0")
    profile_share_url: str = Field(..., description="프로필 공유 딥링크/웹링크로 변환 가능한 API 경로")
    next_level_remaining_points: int = Field(0, description="다음 레벨까지 남은 포인트. 현재 100점 단위로 산정")
    recent_activities: List[UserRecentActivityItem] = Field(default_factory=list, description="최근 활동 목록")
    role_permissions: List[str] = Field(default_factory=list, description="현재 역할/권한 한글 라벨")
    favorite_spaces: List[UserFavoriteSpaceItem] = Field(default_factory=list, description="최근 참여한 공간 카드 목록")
    neighborhood_summary: dict = Field(default_factory=dict, description="동네/지역 요약")
    peer_group_summary: dict = Field(default_factory=dict, description="참여 중인 피어그룹 요약")
    role_summary: Optional[UserRoleSummary] = Field(None, description="역할성/Access Tier 상세 요약")


# Forward ref 해결 (UserProfileDetailResponse.talents -> UserTalentResponse)
UserProfileDetailResponse.model_rebuild()
