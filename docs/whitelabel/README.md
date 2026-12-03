# 화이트라벨 배포본 (파트너 직접 운영)

파트너사는 이 배포본을 **자기 인프라에서 단독 운영**합니다.
배포 하나 = 파트너 하나이므로 멀티테넌시는 없습니다. 브랜드 값은 환경변수로 바꾸고, 빈 DB에 바로 설치할 수 있습니다.

## 파트너 설치 절차

1. `docs/whitelabel/partner.env.example`을 `.env`로 복사해 값을 채운다.
   `WHITELABEL_DISTRIBUTION=true`이면 `[필수]` 값 누락, 위쉐어링 기본값, 공용 비밀키(`JWT_SECRET_KEY`/`FERNET_KEY`) 사용 시
   **API 서버가 기동되지 않는다** (`app/config/brand.py`의 `validate_distribution_config`).
2. 빈 PostgreSQL에 스키마 설치: `uv run alembic upgrade head`
   - 테이블·함수·트리거와 약관 시드까지 생성된다.
3. **약관 교체 (필수)**: 시드 약관 중 4건이 위쉐어링 명의다
   (`settings_service_terms_v1`, `settings_privacy_policy_v1`, `contract_privacy_policy_v1`, `settings_location_terms_v1`).
   파트너사 명의의 법률 문서로 개정 발행해야 한다. 약관 개정 이력은 변경 불가 구조이므로
   DB 직접 수정이 아니라 기존 개정 발행 경로(`publish_term_revision`)를 사용한다.
4. 앱 연결: `/.well-known/apple-app-site-association`(BRAND_IOS_APP_IDS),
   `/.well-known/assetlinks.json`(BRAND_ANDROID_*, 미설정 시 404)이 파트너 앱 기준으로 응답하는지 확인한다.
5. 워커는 기존과 같다: `uv run python -m app.workers.<worker>`
   설정 검증은 **API 서버 기동 시에만** 실행되므로, 같은 `.env`로 API 서버가 정상 기동하는지 먼저 확인한 뒤 워커를 띄운다.

## 브랜드 설정 (`app/config/brand.py`)

| 환경변수 | 사용처 | 기본값 |
|---|---|---|
| `BRAND_NAME` | 앱 열기 페이지, PDF 작성자, 가입증명 소속 기본값 | `WeSharing` |
| `BRAND_NAME_KO` | 증명 PDF/영수증 문구, "OOO 시스템", 가입증명 소개 기본값 | `위쉐어링` |
| `BRAND_PRIMARY_COLOR` | 앱 열기 페이지 버튼 색 | `#4163e1` |
| `BRAND_DOCUMENT_PREFIX` | 증명 문서 번호 (`WSP-YYYYMMDD-0001`) | `WSP` |
| `BRAND_EMAIL_SENDER` | SES 발신자 (필수) | 없음 |
| `BRAND_IOS_APP_IDS` | AASA appID (쉼표 구분, 여러 앱 가능) | `BM9894MS7Y.kr.co.wesharing` |
| `BRAND_IOS_APP_STORE_ID` | QR 안내 페이지 앱 배너·App Store 링크 (필수) | `6781210964` |
| `BRAND_ANDROID_PACKAGE_NAME` | QR 앱 열기(intent), Google Play 링크, assetlinks.json (필수) | 없음 |
| `BRAND_ANDROID_SHA256_CERT_FINGERPRINTS` | assetlinks.json | 없음 → 404 |
| `BRAND_LOGO_PATH` | QR 안내 페이지 로고 (PNG 경로) | 없음 → 로고 없음 |
| `BRAND_TEST_EMAIL_PREFIX` | 테스트 계정 이메일 접두어 (`AUTH_CODE_BYPASS_ENABLED=true`일 때만 사용) | `wesharing` |

기본값은 위쉐어링 값입니다. 파트너 배포에서는 `WHITELABEL_DISTRIBUTION=true`로 기본값 사용을 막습니다.
테스트 계정 인증코드 우회(`AUTH_CODE_BYPASS_ENABLED`)는 기본 꺼져 있고, 배포 모드에서 켜면 기동되지 않습니다
(`tests/test_whitelabel_brand.py`).

의도적으로 남긴 내부 식별자 (사용자에게 보이지 않음):
PDF 폰트/스타일 이름(`WesharingNanumGothic` 등), DID 결제 규칙 ID `WESHARING_EVENT_PAYMENT_V1`
(외부 계약 식별자라 변경 시 연동 확인 필요), OpenAPI 설명의 `wesharing://` 예시.

## QR 입장 주소

QR 입장 기능의 주소는 모두 환경변수로 지정합니다 (`docs/whitelabel/partner.env.example`의 "QR 입장").

| 환경변수 | 용도 | 비웠을 때 |
|---|---|---|
| `QR_ENTRY_BASE_URL` | QR에 담기는 입장 안내 페이지 주소 (`<주소>/entry/check-in`) | `APP_UNIVERSAL_LINK_BASE_URL` |
| `QR_APP_OPEN_BASE_URL` | 안내 페이지에서 앱을 여는 Universal Link 주소 | `QR_ENTRY_BASE_URL` |
| `QR_IOS_STORE_URL`, `QR_ANDROID_STORE_URL` | 설치·업데이트 버튼의 스토어 주소 | 앱 ID·패키지명으로 만든 App Store / Google Play 주소 |
| `QR_LEGACY_ENTRY_URLS` | 주소를 바꾸기 전에 발급한 QR도 계속 인정할 입장 주소 (쉼표 구분) | 없음 |

Android 앱 열기는 `APP_DEEP_LINK_SCHEME`(스킴)과 `BRAND_ANDROID_PACKAGE_NAME`(패키지)을 사용합니다.
입장 주소 도메인은 iOS/Android 앱의 Universal Link·App Link 도메인에도 등록해야 합니다.

## 빈 DB 설치 보정

기존 마이그레이션 이력은 빈 DB에서 그대로 재실행되지 않아, 이미 해당 리비전을 지난 DB에는 영향이 없는 가드를 2곳에 추가했습니다.

| 리비전 | 원인 | 가드 |
|---|---|---|
| `5ea645f0e549` | `46b8fafccf69`가 만든 `norm_category`(미사용)를 다시 CREATE TYPE | `DROP TYPE IF EXISTS norm_category` |
| `9344df158268` | `67a61444a3c7`의 `spaces.governance_mode`(enum)를 다시 add_column | `DROP COLUMN IF EXISTS governance_mode` |
