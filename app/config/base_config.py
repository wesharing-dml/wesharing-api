import os
from dotenv import load_dotenv

load_dotenv()


def _apply_profile_overrides() -> None:
    """
    로컬 실행 시 ENV_PROFILE(dev/stage 등)에 맞춰 공통 키(DB_HOST 등)를 덮어쓴다.
    우선순위:
      1) {PROFILE}_{KEY}          예: STAGE_DB_HOST
      2) {KEY}_{PROFILE}          예: DB_HOST_STAGE
      3) DB_{PROFILE}_{SUFFIX}    예: DB_STAGE_HOST (레거시 호환)
    """
    raw_profile = (os.getenv("ENV_PROFILE") or os.getenv("PROFILE") or "").strip()
    if not raw_profile:
        return

    profile = raw_profile.upper()
    base_keys = [
        "DB_USER",
        "DB_PASSWORD",
        "DB_HOST",
        "DB_PORT",
        "DB_NAME",
        "DID_SERVICE_URL",
        "DID_ISSUER_DID",
        "DID_AUTH_TOKEN",
        "SLM_SERVICE_URL",
        "API_AND_D_SPACE_API_URL",
        "API_AND_D_SPACE_API_KEY",
        "DELIBERATION_SUMMARIZE_API_URL",
        "DELIBERATION_ECS_SUMMARIZE_API_URL",
        "DELIBERATION_DELIBERATE_API_URL",
        "API_AND_D_TIMEOUT_SEC",
        "API_AND_D_SEARCH_TIMEOUT_SEC",
        "SEARCH_API_URL",
        "SEARCH_API_KEY",
        "SEARCH_API_TIMEOUT_SEC",
        "SLM_API_URL",
        "SLM_API_KEY",
        "INTEGRATION_TIMEOUT_SEC",
        "KAKAO_MAP_REST_API_KEY",
        "KAKAO_MAP_COORD_TO_REGION_URL",
        "KAKAO_MAP_TIMEOUT_SEC",
        "KAKAO_OAUTH_REST_API_KEY",
        "KAKAO_OAUTH_CLIENT_SECRET",
        "KAKAO_OAUTH_REDIRECT_URI",
        "KAKAO_OAUTH_TOKEN_URL",
        "KAKAO_OAUTH_USER_INFO_URL",
        "KAKAO_OAUTH_TIMEOUT_SEC",
        "OAUTH_FE_CALLBACK_BASE_URL",
        "NAVER_OAUTH_CLIENT_ID",
        "NAVER_OAUTH_CLIENT_SECRET",
        "NAVER_OAUTH_REDIRECT_URI",
        "NAVER_OAUTH_TOKEN_URL",
        "NAVER_OAUTH_USER_INFO_URL",
        "NAVER_OAUTH_TIMEOUT_SEC",
        "GOOGLE_OAUTH_CLIENT_ID",
        "GOOGLE_OAUTH_CLIENT_SECRET",
        "GOOGLE_OAUTH_REDIRECT_URI",
        "GOOGLE_OAUTH_NATIVE_CLIENT_IDS",
        "GOOGLE_OAUTH_TOKEN_URL",
        "GOOGLE_OAUTH_USER_INFO_URL",
        "GOOGLE_OAUTH_TIMEOUT_SEC",
        "APPLE_OAUTH_CLIENT_IDS",
        "APPLE_OAUTH_ISSUER",
        "APPLE_OAUTH_JWKS_URL",
        "APPLE_OAUTH_TIMEOUT_SEC",
        "EXTERNAL_PAYMENT_BASE_URL",
        "EXTERNAL_PAYMENT_SERVICE_NAME",
        "EXTERNAL_PAYMENT_SECRET_KEY",
        "EXTERNAL_PAYMENT_TIMEOUT_SEC",
        "DID_TIMEOUT_SEC",
        "DID_OUTAGE_BYPASS_ENABLED",
        "SLM_SERVICE_TIMEOUT_SEC",
        "FCM_ENABLED",
        "FCM_PROJECT_ID",
        "FCM_CREDENTIALS_FILE",
        "FCM_CREDENTIALS_JSON",
        "FCM_DRY_RUN",
        "APP_DEEP_LINK_SCHEME",
        "APP_UNIVERSAL_LINK_BASE_URL",
        "APP_LINK_FALLBACK_URL",
        "QR_ENTRY_BASE_URL",
        "QR_APP_OPEN_BASE_URL",
        "GOOGLE_VISION_API_KEY",
        "GOOGLE_VISION_API_URL",
        "GOOGLE_VISION_TIMEOUT_SEC",
        "SPACE_VERIFICATION_OCR_ENABLED",
        "SPACE_VERIFICATION_OCR_MIN_CONFIDENCE",
        "SPACE_VERIFICATION_OCR_ISSUE_MAX_AGE_DAYS",
        "TALENT_VERIFICATION_OCR_ENABLED",
        "TALENT_VERIFICATION_OCR_MIN_CONFIDENCE",
        "AWS_REGION",
        "AWS_S3_BUCKET_NAME",
        "ADMIN_MANUAL_S3_PREFIX",
        "PROVIDER_MANAGEMENT_ENABLED",
        "PROVIDER_ACCOUNT_ENCRYPTION_KEY",
        "PROVIDER_RISK_SURCHARGE_RECIPIENT",
        "PROVIDER_DOCUMENT_BUCKET",
    ]

    for key in base_keys:
        candidates = [
            f"{profile}_{key}",
            f"{key}_{profile}",
        ]
        if key.startswith("DB_"):
            candidates.append(f"DB_{profile}_{key[3:]}")

        for candidate in candidates:
            value = os.getenv(candidate)
            if value is not None and value != "":
                os.environ[key] = value
                break


_apply_profile_overrides()


def _parse_int_set(raw: str, default: set[int] | None = None) -> set[int]:
    if raw is None or raw.strip() == "":
        return set(default or set())
    out: set[int] = set()
    for token in raw.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            out.add(int(token))
        except ValueError:
            continue
    return out


class Config:
    PROVIDER_DOCUMENT_BUCKET = os.getenv("PROVIDER_DOCUMENT_BUCKET", "").strip()
    PROVIDER_ACCOUNT_ENCRYPTION_KEY = os.getenv("PROVIDER_ACCOUNT_ENCRYPTION_KEY", "")
    PROVIDER_MANAGEMENT_ENABLED = os.getenv("PROVIDER_MANAGEMENT_ENABLED", "false").lower() in ("true", "1", "yes")
    PROVIDER_RISK_SURCHARGE_RECIPIENT = os.getenv("PROVIDER_RISK_SURCHARGE_RECIPIENT", "PROVIDER").upper()
    ENVIRONMENT = os.getenv("ENVIRONMENT", os.getenv("APP_ENV", "local"))
    ENV_PROFILE = os.getenv("ENV_PROFILE", os.getenv("PROFILE", "default"))

    DID_SERVICE_URL = os.getenv("DID_SERVICE_URL", "http://localhost:8002")
    DID_ISSUER_DID = os.getenv("DID_ISSUER_DID", "")
    SLM_SERVICE_URL = os.getenv("SLM_SERVICE_URL", "")
    PTC_MCP_URL = os.getenv("PTC_MCP_URL", "http://localhost:8001")
    # API&D 공간 API - 공간 검색/인덱싱 연동. 요청 시 식별자는 space_id 사용.
    API_AND_D_SPACE_API_URL = os.getenv("API_AND_D_SPACE_API_URL", os.getenv("EXTERNAL_SPACE_API_URL", ""))
    API_AND_D_SPACE_API_KEY = os.getenv("API_AND_D_SPACE_API_KEY", os.getenv("EXTERNAL_SPACE_API_KEY", ""))
    API_AND_D_TIMEOUT_SEC = float(os.getenv("API_AND_D_TIMEOUT_SEC", "180"))
    API_AND_D_SEARCH_TIMEOUT_SEC = float(os.getenv("API_AND_D_SEARCH_TIMEOUT_SEC", "30"))
    # 연동 서비스 공통 이름 (업체와 무관). 비우면 위 API_AND_D_* 값을 사용한다.
    # 검색 서비스: 공간 검색·색인(등록/수정/삭제 동기화)
    SEARCH_API_URL = (os.getenv("SEARCH_API_URL", "") or API_AND_D_SPACE_API_URL).rstrip("/")
    SEARCH_API_KEY = os.getenv("SEARCH_API_KEY", "") or API_AND_D_SPACE_API_KEY
    SEARCH_API_TIMEOUT_SEC = float(os.getenv("SEARCH_API_TIMEOUT_SEC", "") or API_AND_D_SEARCH_TIMEOUT_SEC)
    # SLM 서비스: 위험도 평가·규칙 변경 제안·리뷰 요약·공간 이미지 검토·숙의 요약/심의
    SLM_API_URL = (os.getenv("SLM_API_URL", "") or API_AND_D_SPACE_API_URL).rstrip("/")
    SLM_API_KEY = os.getenv("SLM_API_KEY", "") or API_AND_D_SPACE_API_KEY
    # 검색 질의 외 연동 요청(색인 포함) 타임아웃
    INTEGRATION_TIMEOUT_SEC = float(os.getenv("INTEGRATION_TIMEOUT_SEC", "") or API_AND_D_TIMEOUT_SEC)
    KAKAO_MAP_REST_API_KEY = os.getenv("KAKAO_MAP_REST_API_KEY", "")
    KAKAO_MAP_ADDRESS_SEARCH_URL = os.getenv("KAKAO_MAP_ADDRESS_SEARCH_URL", "https://dapi.kakao.com/v2/local/search/address.json")
    KAKAO_MAP_COORD_TO_REGION_URL = os.getenv(
        "KAKAO_MAP_COORD_TO_REGION_URL",
        "https://dapi.kakao.com/v2/local/geo/coord2regioncode.json",
    )
    KAKAO_MAP_TIMEOUT_SEC = float(os.getenv("KAKAO_MAP_TIMEOUT_SEC", "60"))
    # Kakao Login OAuth. Keep these separate from the Kakao Map key because
    # Kakao Login requires the REST API key registered for the login app.
    KAKAO_OAUTH_REST_API_KEY = os.getenv("KAKAO_OAUTH_REST_API_KEY", "")
    KAKAO_OAUTH_CLIENT_SECRET = os.getenv("KAKAO_OAUTH_CLIENT_SECRET", "")
    KAKAO_OAUTH_REDIRECT_URI = os.getenv("KAKAO_OAUTH_REDIRECT_URI", "").strip()
    KAKAO_OAUTH_TOKEN_URL = os.getenv("KAKAO_OAUTH_TOKEN_URL", "https://kauth.kakao.com/oauth/token")
    KAKAO_OAUTH_USER_INFO_URL = os.getenv("KAKAO_OAUTH_USER_INFO_URL", "https://kapi.kakao.com/v2/user/me")
    KAKAO_OAUTH_TIMEOUT_SEC = float(os.getenv("KAKAO_OAUTH_TIMEOUT_SEC", "10"))
    # The OAuth provider returns to the API load balancer. Only the one-time
    # authorization code is then relayed to this configured FE callback base URL.
    OAUTH_FE_CALLBACK_BASE_URL = os.getenv("OAUTH_FE_CALLBACK_BASE_URL", "").strip().rstrip("/")
    # Naver Login OAuth. The server exchanges the authorization code and uses
    # Naver's immutable profile ID only for the local account link.
    NAVER_OAUTH_CLIENT_ID = os.getenv("NAVER_OAUTH_CLIENT_ID", "")
    NAVER_OAUTH_CLIENT_SECRET = os.getenv("NAVER_OAUTH_CLIENT_SECRET", "")
    NAVER_OAUTH_REDIRECT_URI = os.getenv("NAVER_OAUTH_REDIRECT_URI", "").strip()
    NAVER_OAUTH_TOKEN_URL = os.getenv("NAVER_OAUTH_TOKEN_URL", "https://nid.naver.com/oauth2.0/token")
    NAVER_OAUTH_USER_INFO_URL = os.getenv("NAVER_OAUTH_USER_INFO_URL", "https://openapi.naver.com/v1/nid/me")
    NAVER_OAUTH_TIMEOUT_SEC = float(os.getenv("NAVER_OAUTH_TIMEOUT_SEC", "10"))
    # Google OAuth for a web OAuth client. The authorization code may be bound
    # to PKCE, in which case the client also sends code_verifier to this API.
    GOOGLE_OAUTH_CLIENT_ID = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "")
    GOOGLE_OAUTH_CLIENT_SECRET = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "")
    GOOGLE_OAUTH_REDIRECT_URI = os.getenv("GOOGLE_OAUTH_REDIRECT_URI", "").strip()
    # Native SDK access tokens are validated through Google's user-info API.
    # Keep known native client IDs for environment configuration and future
    # audience validation without conflating them with the web OAuth client.
    GOOGLE_OAUTH_NATIVE_CLIENT_IDS = tuple(
        client_id.strip()
        for client_id in os.getenv("GOOGLE_OAUTH_NATIVE_CLIENT_IDS", "").split(",")
        if client_id.strip()
    )
    GOOGLE_OAUTH_TOKEN_URL = os.getenv("GOOGLE_OAUTH_TOKEN_URL", "https://oauth2.googleapis.com/token")
    GOOGLE_OAUTH_USER_INFO_URL = os.getenv("GOOGLE_OAUTH_USER_INFO_URL", "https://openidconnect.googleapis.com/v1/userinfo")
    GOOGLE_OAUTH_TIMEOUT_SEC = float(os.getenv("GOOGLE_OAUTH_TIMEOUT_SEC", "10"))
    # Apple native Sign in returns a signed identity token rather than an
    # access token. Only configured app bundle IDs / service IDs are accepted
    # as JWT audiences.
    APPLE_OAUTH_CLIENT_IDS = tuple(
        client_id.strip()
        for client_id in os.getenv("APPLE_OAUTH_CLIENT_IDS", "").split(",")
        if client_id.strip()
    )
    APPLE_OAUTH_ISSUER = os.getenv("APPLE_OAUTH_ISSUER", "https://appleid.apple.com")
    APPLE_OAUTH_JWKS_URL = os.getenv("APPLE_OAUTH_JWKS_URL", "https://appleid.apple.com/auth/keys")
    APPLE_OAUTH_TIMEOUT_SEC = float(os.getenv("APPLE_OAUTH_TIMEOUT_SEC", "10"))
    DID_TIMEOUT_SEC = float(os.getenv("DID_TIMEOUT_SEC", "600"))
    DID_OUTAGE_BYPASS_ENABLED = os.getenv("DID_OUTAGE_BYPASS_ENABLED", "false").lower() in ("true", "1", "yes")
    # 테스트 계정(@test.com, BRAND_TEST_EMAIL_PREFIX) 인증코드 우회. 운영에서는 false 유지
    AUTH_CODE_BYPASS_ENABLED = os.getenv("AUTH_CODE_BYPASS_ENABLED", "false").lower() in ("true", "1", "yes")
    # stage 환경 앱 심사 계정 (인증 메일 없이 아무 6자리 코드로 로그인). 비우면 사용 안 함
    APP_REVIEW_LOGIN_EMAIL = os.getenv("APP_REVIEW_LOGIN_EMAIL", "").strip().lower()
    # Authledger verifier timeouts are inconclusive. If a user already has signup DID
    # metadata, allow sign-in on verifier timeout while still blocking explicit failures.
    DID_ALLOW_SIGNIN_ON_VERIFICATION_TIMEOUT = os.getenv(
        "DID_ALLOW_SIGNIN_ON_VERIFICATION_TIMEOUT",
        "true",
    ).lower() in ("true", "1", "yes")
    DID_SIGNIN_VERIFICATION_TIMEOUT_SEC = float(os.getenv("DID_SIGNIN_VERIFICATION_TIMEOUT_SEC", "5"))
    DID_PAYMENT_CONTRACT_TIMEOUT_SEC = float(os.getenv("DID_PAYMENT_CONTRACT_TIMEOUT_SEC", "30"))
    DID_ALLOW_USAGE_PROOF_BYPASS_ON_DEV = os.getenv(
        "DID_ALLOW_USAGE_PROOF_BYPASS_ON_DEV",
        "true" if ENV_PROFILE.lower() == "dev" or ENVIRONMENT.lower() in {"dev", "develop"} else "false",
    ).lower() in ("true", "1", "yes")
    DID_ALLOW_OWNERSHIP_PROOF_BYPASS_ON_DEV = os.getenv(
        "DID_ALLOW_OWNERSHIP_PROOF_BYPASS_ON_DEV",
        "true" if ENV_PROFILE.lower() == "dev" or ENVIRONMENT.lower() in {"dev", "develop"} else "false",
    ).lower() in ("true", "1", "yes")
    SLM_SERVICE_TIMEOUT_SEC = float(os.getenv("SLM_SERVICE_TIMEOUT_SEC", "600"))
    DELIBERATION_SUMMARIZE_API_URL = os.getenv(
        "DELIBERATION_SUMMARIZE_API_URL",
        f"{SLM_API_URL}/api/deliberation-proposals/summarize" if SLM_API_URL else "",
    )
    DELIBERATION_ECS_SUMMARIZE_API_URL = os.getenv(
        "DELIBERATION_ECS_SUMMARIZE_API_URL",
        f"{SLM_API_URL}/api/deliberation-proposals/ecs/summarize" if SLM_API_URL else "",
    )
    DELIBERATION_DELIBERATE_API_URL = os.getenv(
        "DELIBERATION_DELIBERATE_API_URL",
        f"{SLM_API_URL}/api/deliberation-proposals/deliberate" if SLM_API_URL else "",
    )

    # API Configuration
    API_HOST = os.getenv("API_HOST", "0.0.0.0")
    API_PORT = int(os.getenv("API_PORT", "8000"))

    # CORS Configuration
    CORS_ORIGINS = os.getenv("CORS_ORIGINS", "*").split(",")

    # Logging Configuration
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

    DB_USER = os.getenv("DB_USER", "user")
    DB_PASSWORD = os.getenv("DB_PASSWORD", "password")
    DB_HOST = os.getenv("DB_HOST", "localhost")
    DB_PORT = os.getenv("DB_PORT", "5432")
    DB_NAME = os.getenv("DB_NAME", "dbname")

    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "wesharing")
    FERNET_KEY = os.getenv("FERNET_KEY", "")  # Fernet 암호화 키

    AWS_REGION = os.getenv("AWS_REGION", "ap-northeast-2").strip()
    AWS_S3_BUCKET_NAME = os.getenv("AWS_S3_BUCKET_NAME", "wesharing-dev").strip()
    ADMIN_MANUAL_S3_PREFIX = os.getenv("ADMIN_MANUAL_S3_PREFIX", "admin/manuals").strip().strip("/")
    AWS_S3_PUBLIC_BASE_URL = os.getenv("AWS_S3_PUBLIC_BASE_URL", "")  # CloudFront 등 공개 URL (없으면 bucket.s3.region URL 사용)

    # FCM Push
    FCM_ENABLED = os.getenv("FCM_ENABLED", "false").lower() in ("true", "1", "yes")
    FCM_PROJECT_ID = os.getenv("FCM_PROJECT_ID", "")
    FCM_CREDENTIALS_FILE = os.getenv("FCM_CREDENTIALS_FILE", "")
    FCM_CREDENTIALS_JSON = os.getenv("FCM_CREDENTIALS_JSON", "")
    FCM_DRY_RUN = os.getenv("FCM_DRY_RUN", "true").lower() in ("true", "1", "yes")

    # 이벤트 리스크: True면 외부 API 대신 내부 규칙 매칭 기반 리스크 스코어 사용
    USE_INTERNAL_RISK_CALC = os.getenv("USE_INTERNAL_RISK_CALC", "false").lower() in ("true", "1", "yes")

    # Payment System v3 Configuration
    PLATFORM_FEE_RATE = float(os.getenv("PLATFORM_FEE_RATE", "10.0"))  # 플랫폼 수수료율 (%)
    COMMUNITY_CONTRIBUTION_RATE = float(os.getenv("COMMUNITY_CONTRIBUTION_RATE", "4.0"))  # 커뮤니티 기여금율 (%)
    DID_AUTH_TOKEN = os.getenv("DID_AUTH_TOKEN", "")

    # O2 Plus External Payment (오투 연동)
    EXTERNAL_PAYMENT_ENABLED = os.getenv("EXTERNAL_PAYMENT_ENABLED", "true").lower() in ("true", "1", "yes")
    EXTERNAL_PAYMENT_BASE_URL = os.getenv("EXTERNAL_PAYMENT_BASE_URL", "").rstrip("/")
    EXTERNAL_PAYMENT_PREPARE_PATH = "/api/v1/payments"
    EXTERNAL_PAYMENT_CONFIRM_PATH = "/api/v1/payments/confirm"
    EXTERNAL_PAYMENT_SERVICE_NAME = os.getenv("EXTERNAL_PAYMENT_SERVICE_NAME", "main-api")
    EXTERNAL_PAYMENT_SECRET_KEY = os.getenv("EXTERNAL_PAYMENT_SECRET_KEY", "")
    EXTERNAL_PAYMENT_TIMEOUT_SEC = float(os.getenv("EXTERNAL_PAYMENT_TIMEOUT_SEC", "600"))
    # 임시 QA 모드: 명시적으로 켠 환경에서만 PATCH 제출 시 외부 결제 호출을 생략합니다.
    PAYMENT_SKIP_EXTERNAL_ON_PATCH = os.getenv("PAYMENT_SKIP_EXTERNAL_ON_PATCH", "false").lower() in ("true", "1", "yes")
    PAYMENT_BYPASS_COMPLETION_ENABLED = os.getenv(
        "PAYMENT_BYPASS_COMPLETION_ENABLED",
        "true" if ENV_PROFILE.lower() in {"dev", "stage"} or ENVIRONMENT.lower() in {"dev", "develop", "stage", "staging"} else "false",
    ).lower() in ("true", "1", "yes")

    # CS 문의 관리
    CS_ADMIN_USER_IDS = _parse_int_set(os.getenv("CS_ADMIN_USER_IDS", "1008"), default={1008})

    # App deep/universal links.
    # ENV_PROFILE 적용 시 DEV_APP_UNIVERSAL_LINK_BASE_URL, STAGE_APP_UNIVERSAL_LINK_BASE_URL 등으로 덮어쓸 수 있다.
    APP_DEEP_LINK_SCHEME = os.getenv("APP_DEEP_LINK_SCHEME", "wesharing").rstrip(":/")
    APP_UNIVERSAL_LINK_BASE_URL = os.getenv("APP_UNIVERSAL_LINK_BASE_URL", "https://wesharing.co.kr").rstrip("/")
    APP_LINK_FALLBACK_URL = os.getenv("APP_LINK_FALLBACK_URL", APP_UNIVERSAL_LINK_BASE_URL).rstrip("/")

    QR_ENTRY_BASE_URL = os.getenv("QR_ENTRY_BASE_URL", "").rstrip("/")
    QR_APP_OPEN_BASE_URL = os.getenv("QR_APP_OPEN_BASE_URL", "").rstrip("/")

    # Space verification OCR auto review.
    SPACE_VERIFICATION_OCR_ENABLED = os.getenv("SPACE_VERIFICATION_OCR_ENABLED", "true").lower() in ("true", "1", "yes")
    SPACE_VERIFICATION_OCR_MIN_CONFIDENCE = float(os.getenv("SPACE_VERIFICATION_OCR_MIN_CONFIDENCE", "0.90"))
    SPACE_VERIFICATION_OCR_ISSUE_MAX_AGE_DAYS = int(os.getenv("SPACE_VERIFICATION_OCR_ISSUE_MAX_AGE_DAYS", "183"))
    TALENT_VERIFICATION_OCR_ENABLED = os.getenv("TALENT_VERIFICATION_OCR_ENABLED", "true").lower() in ("true", "1", "yes")
    TALENT_VERIFICATION_OCR_MIN_CONFIDENCE = float(os.getenv("TALENT_VERIFICATION_OCR_MIN_CONFIDENCE", "0.80"))
    GOOGLE_VISION_API_KEY = os.getenv("GOOGLE_VISION_API_KEY", "")
    GOOGLE_VISION_API_URL = os.getenv("GOOGLE_VISION_API_URL", "https://vision.googleapis.com/v1/images:annotate")
    GOOGLE_VISION_TIMEOUT_SEC = float(os.getenv("GOOGLE_VISION_TIMEOUT_SEC", "30"))


config = Config()
