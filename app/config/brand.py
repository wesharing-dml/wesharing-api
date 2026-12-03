"""화이트라벨 브랜드 설정.

기본값은 기존 위쉐어링 값이라 설정하지 않으면 동작이 바뀌지 않는다.
파트너 배포본은 WHITELABEL_DISTRIBUTION=true 로 실행하며, 이때 validate_distribution_config() 가
필수 값 누락이나 위쉐어링 기본값/공용 비밀키 사용을 기동 단계에서 막는다.
"""

import os
import re

from . import base_config  # noqa: F401  (.env 를 먼저 로드)

_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def _csv(name: str, default: str = "") -> tuple[str, ...]:
    return tuple(item.strip() for item in os.getenv(name, default).split(",") if item.strip())


def _color(name: str, default: str) -> str:
    value = os.getenv(name, default).strip()
    return value if _HEX_COLOR.match(value) else default


class BrandConfig:
    # 사용자에게 보이는 서비스명 (영문/국문)
    NAME = os.getenv("BRAND_NAME", "WeSharing").strip()
    NAME_KO = os.getenv("BRAND_NAME_KO", "위쉐어링").strip()
    PRIMARY_COLOR = _color("BRAND_PRIMARY_COLOR", "#4163e1")

    # 증명 문서 번호 접두어 (예: WSP-20260612-0001)
    _prefix = os.getenv("BRAND_DOCUMENT_PREFIX", "WSP").strip().upper()
    DOCUMENT_PREFIX = _prefix if re.fullmatch(r"[A-Z]{2,8}", _prefix) else "WSP"

    # 시스템 이메일 발신자 (SES 에서 인증된 주소)
    EMAIL_SENDER = os.getenv("BRAND_EMAIL_SENDER", "").strip()

    # iOS Universal Link: "<TeamID>.<BundleID>" 쉼표 구분
    IOS_APP_IDS = _csv("BRAND_IOS_APP_IDS", "BM9894MS7Y.kr.co.wesharing")
    # Android App Link: 패키지명과 서명 인증서 SHA-256 (쉼표 구분). 비우면 assetlinks.json 은 404
    ANDROID_PACKAGE_NAME = os.getenv("BRAND_ANDROID_PACKAGE_NAME", "").strip()
    ANDROID_SHA256_CERT_FINGERPRINTS = _csv("BRAND_ANDROID_SHA256_CERT_FINGERPRINTS")
    # App Store 앱 ID (QR 체크인 안내 페이지의 스마트 앱 배너·설치 링크). 비우면 배너 없음
    IOS_APP_STORE_ID = os.getenv("BRAND_IOS_APP_STORE_ID", "6781210964").strip()
    # QR 체크인 안내 페이지 상단 로고 (PNG 파일 경로). 비우면 로고 없음
    LOGO_PATH = os.getenv("BRAND_LOGO_PATH", "").strip()

    # QR 체크인 안내 페이지의 스토어 주소. 비우면 앱 ID/패키지명으로 만든 기본 스토어 주소
    QR_IOS_STORE_URL = os.getenv("QR_IOS_STORE_URL", "").strip() or (
        f"https://apps.apple.com/app/id{IOS_APP_STORE_ID}" if IOS_APP_STORE_ID else ""
    )
    QR_ANDROID_STORE_URL = os.getenv("QR_ANDROID_STORE_URL", "").strip() or (
        f"https://play.google.com/store/apps/details?id={ANDROID_PACKAGE_NAME}" if ANDROID_PACKAGE_NAME else ""
    )
    # 예전에 발급한 QR 의 입장 주소 (쉼표 구분, https). QR_ENTRY_BASE_URL 이 바뀌어도 이 주소의 QR 은 계속 인정
    QR_LEGACY_ENTRY_URLS = _csv("QR_LEGACY_ENTRY_URLS")

    # 인증코드 우회 테스트 계정 이메일 접두어. 비우면 접두어 우회 없음
    TEST_EMAIL_PREFIX = os.getenv("BRAND_TEST_EMAIL_PREFIX", "wesharing").strip()

    @classmethod
    def system_actor_ko(cls) -> str:
        return f"{cls.NAME_KO} 시스템"


brand = BrandConfig()


# 파트너 배포본에서 반드시 직접 지정해야 하는 값
DISTRIBUTION_REQUIRED_ENV = (
    "BRAND_NAME",
    "BRAND_NAME_KO",
    "BRAND_EMAIL_SENDER",
    "BRAND_IOS_APP_IDS",
    "BRAND_IOS_APP_STORE_ID",
    "BRAND_ANDROID_PACKAGE_NAME",
    "JWT_SECRET_KEY",
    "FERNET_KEY",
    "APP_DEEP_LINK_SCHEME",
    "APP_UNIVERSAL_LINK_BASE_URL",
    "AWS_S3_BUCKET_NAME",
    "CS_ADMIN_USER_IDS",
    "SLM_SERVICE_URL",
)

# 배포본에서 그대로 쓰면 안 되는 위쉐어링 값 (비밀키는 모든 배포가 공유하게 되므로 특히 금지)
_FORBIDDEN_DEFAULTS = {
    "JWT_SECRET_KEY": {"wesharing"},
    "FERNET_KEY": {"35zPO4cxyFQOzxfUJqwiOhUWgPvB1fapMAhZ2wCh5u8=", ""},
    "BRAND_NAME": {"WeSharing"},
    "BRAND_NAME_KO": {"위쉐어링"},
    "BRAND_IOS_APP_IDS": {"BM9894MS7Y.kr.co.wesharing"},
    "BRAND_IOS_APP_STORE_ID": {"6781210964"},
    "BRAND_ANDROID_PACKAGE_NAME": {"kr.co.wesharing"},
    "APP_DEEP_LINK_SCHEME": {"wesharing"},
    "APP_UNIVERSAL_LINK_BASE_URL": {"https://wesharing.co.kr"},
    "AWS_S3_BUCKET_NAME": {"wesharing-dev"},
}


def is_distribution() -> bool:
    return os.getenv("WHITELABEL_DISTRIBUTION", "false").strip().lower() in ("true", "1", "yes")


def distribution_config_errors(environ=None) -> list[str]:
    env = os.environ if environ is None else environ
    errors = []
    for name in DISTRIBUTION_REQUIRED_ENV:
        value = (env.get(name) or "").strip()
        if not value:
            errors.append(f"{name} is required")
        elif value.rstrip("/") in _FORBIDDEN_DEFAULTS.get(name, set()):
            errors.append(f"{name} must not use the WeSharing default")
    if 0 < len((env.get("JWT_SECRET_KEY") or "").strip()) < 32:
        errors.append("JWT_SECRET_KEY must be at least 32 characters")
    if (env.get("AUTH_CODE_BYPASS_ENABLED") or "").strip().lower() in ("true", "1", "yes"):
        errors.append("AUTH_CODE_BYPASS_ENABLED must be false")
    return errors


def validate_distribution_config() -> None:
    """WHITELABEL_DISTRIBUTION=true 일 때 설정이 불완전하면 기동을 중단한다."""
    if not is_distribution():
        return
    errors = distribution_config_errors()
    if errors:
        raise RuntimeError("whitelabel distribution config invalid: " + "; ".join(errors))
