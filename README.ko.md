# PTC API (화이트라벨 배포본)

[English](README.md) | **한국어**

공간·재능을 가진 사람과 이를 이용하려는 사람을 연결하고, 이용 규칙을 **참여자 숙의**로 정하고 지켜 가는
커뮤니티 공유 플랫폼의 백엔드 API입니다.
파트너사는 이 배포본을 **자기 인프라에서 단독 운영**합니다. 배포본 하나가 파트너 하나에 대응하므로 멀티테넌시는 없습니다.

- 설치·브랜드 설정·약관 교체·업데이트 반영: [`docs/whitelabel/README.md`](docs/whitelabel/README.md)
- 환경변수 템플릿: [`docs/whitelabel/partner.env.example`](docs/whitelabel/partner.env.example)
- 기능 흐름·API 연동 문서: [`docs/README.md`](docs/README.md)

## 주요 기능

| 영역 | 내용 |
|---|---|
| 회원·인증 | 이메일 인증, 카카오/네이버/구글/애플 소셜 로그인, JWT 세션, DID 기반 가입·이용 증명 |
| 공간 | 공간 등록·규칙 설정, 소유/이용 권한 검증(OCR), 캘린더·운영시간, 외부 공간 API 동기화, 리스크 스코어 계산 |
| 재능 | 재능 등록, 자격 검증(OCR) |
| 이벤트 | 이벤트 제안 → 자동 승인 / 경량 숙의 / 일반 숙의, 참가·출석(QR), 예약, 리뷰와 리뷰 요약 |
| 숙의·규칙 | 숙의 의견·증빙 제출, 피어 그룹, 규칙 변경 제안과 현행 규칙 반영, 변경 알림 |
| 결제·정산 | 이벤트 결제(외부 결제 서비스), 플랫폼 수수료·커뮤니티 기여금, 정산 증빙 |
| 신뢰·증명 | 운영 이력, 증명 패키지 PDF, 신뢰 영수증, 뱃지·추천(endorsement) |
| 운영 | 약관 개정·동의 이력, 사용자 매뉴얼, CS 문의, 콘텐츠 모더레이션, 공급자(provider) 관리, 푸시 알림 |
| 대화형 진입점 | `/api/chats/` — 사용자 메시지를 SLM 서버로 보내 의도를 분류하고, 의도에 맞는 응답 카드를 구성 |

## 아키텍처

```
            모바일 앱 / 웹 (FE)
                   │ HTTPS
                   ▼
┌─────────────────────────────────────────────┐
│ API 서버 (FastAPI · uvicorn)                 │
│  middlewares  요청 로깅 → 인증(JWT) → CORS    │
│               → 모더레이션 조회 컨텍스트      │
│  routes       /api/*, /health_check,         │
│               /open/*, /.well-known/*        │
│  services     도메인 로직 · 외부 연동 클라이언트│
│  models       SQLAlchemy                     │
│  startup      운영 이력 유지보수 루프         │
└──────┬──────────────────────────┬───────────┘
       │                          │
       ▼                          ▼
┌──────────────┐         ┌──────────────────────┐
│ PostgreSQL   │◀────────│ 워커 (app/workers)    │
│ (Alembic)    │         │  푸시 발송·만료 처리   │
└──────────────┘         │  이벤트 오픈/마감      │
                         │  규칙 변경 반영        │
                         │  공간 동기화 재시도    │
                         └──────────────────────┘
       │
       ▼ 외부 연동
  DID · 결제 · 검색 서비스 · SLM 서비스 · 대화 의도 분류(SLM)
  AWS(S3·SES) · FCM · 카카오맵 · Google Vision OCR · 소셜 로그인
```

- **API 서버**와 **워커**는 같은 코드베이스·같은 `.env`·같은 DB를 사용하고, 프로세스만 분리해 실행합니다.
- 모든 비즈니스 API는 `/api` 아래에 있으며, 공통으로 활동 제한 검사(`enforce_activity_access`)를 거칩니다.
- DB 접근은 API 서버가 비동기(asyncpg), Alembic이 동기(psycopg2)입니다.
- 응답 형식과 에러 코드는 `app/utils/api_response.py`, `app/constants/response_codes.py`로 통일되어 있습니다
  (목록: `docs/error_codes.csv`).
- 사용자 메시지와 API 설명은 한국어입니다 (일부 알림·약관은 `app/i18n`으로 영어도 지원).

### 워커

| 모듈 | 역할 |
|---|---|
| `continuous_service_worker` | 아래 푸시·이벤트·규칙 변경 워커를 하나의 장기 실행 프로세스에서 주기적으로 실행 |
| `push_dispatch_worker` | 대기 중 푸시 발송, 모더레이션 유지보수, 만료된 공간 검증 요청 처리, 재능 OCR 재시도 |
| `event_lifecycle_worker` | 예정된 이벤트 오픈/마감 적용 |
| `rule_change_current_worker` | 규칙 변경 outbox 처리, 만료 데이터 정리 |
| `space_sync_retry_worker` | 외부 공간 동기화 실패 건 재시도 |

```bash
uv run python -m app.workers.continuous_service_worker
uv run python -m app.workers.space_sync_retry_worker
```

### 외부 연동

연동 주소와 키는 모두 환경변수로 설정합니다 (`app/config/base_config.py`, `docs/whitelabel/partner.env.example`).

| 연동 | 용도 | 주요 환경변수 |
|---|---|---|
| DID | 가입·이용·소유 증명 발급과 검증, 결제 규칙 | `DID_SERVICE_URL`, `DID_ISSUER_DID`, `DID_AUTH_TOKEN` |
| 외부 결제 | 이벤트 결제·환불 | `EXTERNAL_PAYMENT_*` |
| 검색 서비스 | 공간 검색·색인(공간 등록/수정/삭제 동기화) | `SEARCH_API_URL`, `SEARCH_API_KEY`, `SEARCH_API_TIMEOUT_SEC` |
| SLM 서비스 | 이벤트 위험도 평가, 규칙 변경 제안, 리뷰 요약, 공간 이미지 검토, 숙의 요약·심의 | `SLM_API_URL`, `SLM_API_KEY`, `INTEGRATION_TIMEOUT_SEC` (주소별로 다르게 쓰려면 `DELIBERATION_*_API_URL`) |
| 대화 의도 분류(SLM) | `/api/chats/` 의도 분류 | `SLM_SERVICE_URL` |
| AWS | S3 파일 저장, SES 메일 발송 | `AWS_REGION`, `AWS_S3_BUCKET_NAME` |
| Firebase | FCM 푸시 | `FCM_*` |
| 카카오맵 | 주소 검색·좌표 변환 | `KAKAO_MAP_*` |
| Google Vision | 공간/재능 검증 서류 OCR | `GOOGLE_VISION_API_*`, `*_OCR_ENABLED` |
| 소셜 로그인 | 카카오·네이버·구글·애플 | `KAKAO_OAUTH_*`, `NAVER_OAUTH_*`, `GOOGLE_OAUTH_*`, `APPLE_OAUTH_*` |

## 디렉터리 구조

```
app/
  main.py          FastAPI 앱, 미들웨어·예외 처리, 앱 링크(/open, /.well-known)
  config/          환경변수(base_config), 브랜드 설정(brand), DB 엔진(db)
  middlewares/     인증, 요청 로깅
  routes/          API 엔드포인트 (api.py 에서 /api 아래로 묶음)
  services/        도메인 로직과 외부 연동 클라이언트
  models/          SQLAlchemy 모델
  schemas/         요청/응답 Pydantic 스키마
  workers/         백그라운드 워커
  static/          QR 체크인 안내 페이지
  utils/ i18n/ constants/ assets/
alembic/           DB 마이그레이션 (빈 DB 설치 포함)
tests/             테스트
openapi.json       OpenAPI 명세 (openapi/ 에 영역별 명세)
docs/              기능 흐름·연동 문서, docs/whitelabel/ 배포 안내
Dockerfile         API 서버 이미지 (포트 80, /health_check)
```

## 실행

요구 사항: Python 3.11 이상 (Docker 이미지는 3.13), [uv](https://github.com/astral-sh/uv), PostgreSQL

```bash
# 의존성 설치
uv sync

# 환경변수 (값 설명은 docs/whitelabel/README.md)
cp docs/whitelabel/partner.env.example .env

# 빈 DB에 스키마·시드 설치
uv run alembic upgrade head

# API 서버
uv run python -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# 워커
uv run python -m app.workers.continuous_service_worker
```

Docker:

```bash
docker build -t ptc-api .
docker run --env-file .env -p 8000:80 ptc-api
```

`WHITELABEL_DISTRIBUTION=true`이면 필수 설정 누락이나 기본 비밀키 사용 시 API 서버가 기동되지 않습니다.

## 개발

```bash
# 테스트
uv run python -m unittest discover tests

# 린트
ruff check .

# 마이그레이션 생성
uv run alembic revision --autogenerate -m "message"
```
