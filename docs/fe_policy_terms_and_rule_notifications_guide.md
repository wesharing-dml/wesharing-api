# FE 정책 약관 및 룰 변경 알림 연동 가이드

이 문서는 설정 약관, 룰 변경 제안 알림, 나의 활동 정렬, 로그인 수단 표시 변경을 반영하기 위한 FE 연동 기준이다. 모든 인증 API는 기존 Bearer 토큰을 사용한다.

## 1. 설정의 법정 약관

설정 화면의 약관 메뉴는 아래 세 항목만 노출한다. 예약 조건부 허가 기본 조건이나 공간별 운영 규칙은 이 화면에 표시하지 않는다.

| 화면 표기 | term_key | 필수 여부 |
| --- | --- | --- |
| 서비스 이용약관 | `settings_service_terms_v1` | 필수 |
| 개인정보처리방침 | `settings_privacy_policy_v1` | 필수 |
| 위치기반서비스 이용약관 | `settings_location_terms_v1` | 선택 |

### 약관 본문 조회

```http
GET /api/terms/settings?locale=ko
```

- 응답 `items`의 `title`, `content`, `is_required`, `metadata`를 그대로 사용한다.
- 한국어 이외의 locale은 해당 언어 문서가 없으면 한국어 본문으로 반환될 수 있다.
- 목록 순서는 서버의 `sort_order`를 유지한다.

### 동의 기록

회원가입 완료 후 인증 토큰을 받은 상태에서 필수 약관 두 건의 동의를 기록한다. 동의 기록에 실패하면 가입 완료 처리를 진행하지 않는다.

```http
POST /api/terms/consents
Content-Type: application/json
Authorization: Bearer <token>

{
  "term_keys": [
    "settings_service_terms_v1",
    "settings_privacy_policy_v1"
  ],
  "consent_source": "signup",
  "locale": "ko"
}
```

설정에서 다시 동의하거나 최신 버전을 확인할 때는 `consent_source`를 `settings`로 보낸다. 동일 버전에 이미 동의한 경우 서버는 중복 이력을 만들지 않는다.

### 위치 기능 동의와 철회

현재 위치를 서버에 전송하는 지도·주변 탐색 기능 진입 전, 위치 약관을 별도로 보여 주고 앱의 위치 권한과 함께 동의를 받는다.

```http
POST /api/terms/consents
Content-Type: application/json
Authorization: Bearer <token>

{
  "term_keys": ["settings_location_terms_v1"],
  "consent_source": "location_feature",
  "locale": "ko"
}
```

- 동의를 거부하면 위치 기반 정렬·주변 탐색만 제한하고 다른 기능은 계속 이용할 수 있게 한다.
- 동의 이력은 `GET /api/terms/me/consents`로 조회한다.
- 위치 약관 동의 철회는 `DELETE /api/terms/consents/settings_location_terms_v1`를 사용한다.
- 철회 후에는 단말 위치 권한도 해제 안내하고, 위도·경도 또는 지도 경계값을 API로 전송하지 않는다.

## 2. 룰 변경 제안 알림

공간 소유자에게 새 룰 변경 제안이 생성될 때 한 번만 인앱 알림과 푸시가 발송된다. SLM 제안과 승인된 로컬 간단·함께조정 후보를 포함한다. 재알림, 결정 완료 알림, 적용 완료 알림은 없다.

알림 목록은 아래 API를 사용한다.

```http
GET /api/notifications/me?category=issue_rule_adjustment
PATCH /api/notifications/{notification_id}/read
```

대상 알림은 다음 조건으로 처리한다.

| 필드 | 값 |
| --- | --- |
| `action_code` | `RULE_CHANGE_PROPOSAL_CREATED` |
| `category` | `issue_rule_adjustment` |
| `target_params.space_id` | 공간 ID |
| `target_params.rule_change_proposal_id` | DML 룰 변경 제안 ID |
| `target_params.apind_proposal_id` | SLM 제안 ID |
| `target_params.fallback_endpoint` | 상세 조회가 불가능할 때 사용할 목록 API 경로 |

OS 푸시 클릭은 먼저 알림 목록으로 이동한다. 앱 안의 알림 카드를 누르면 먼저 읽음 처리하고, `space_id`와 `rule_change_proposal_id`로 룰 변경 제안 상세 화면으로 이동한다. 상세 대상이 없거나 삭제된 경우 해당 공간의 룰 변경 제안 목록 화면으로 이동한다. 자세한 신규 필드는 `fe_live_issue_receipts_and_push_20261006.md`를 참고한다.

`RULE_CHANGE_PROPOSAL_CREATED`은 Trust 목적지 알림이다. Trust 탭의 미읽음 수와 `issue_rule_adjustment` 카테고리 목록에 포함한다.

## 3. 나의 활동 목록 정렬

```http
GET /api/events/me?role_scope=operating
GET /api/events/me?role_scope=participating
GET /api/events/me
```

FE는 응답을 다시 날짜순으로 정렬하지 않고 서버 반환 순서를 그대로 사용한다.

- `operating`: 진행 상태 우선순위를 유지한 뒤, 같은 상태에서는 이벤트 생성일 최신순이다.
- `participating`: 입장 가능·진행 상태 등 우선순위를 유지한 뒤, 같은 상태에서는 참여 신청일 최신순이다.
- 전체 목록: 주최자와 참여자로 겹치는 같은 이벤트는 한 번만 표시되며 주최 이벤트가 우선이다.

## 4. 로그인 수단 표시

```http
GET /api/users/me
```

응답에 `email`과 `login_methods`가 포함된다.

```json
{
  "email": "tester@example.com",
  "login_methods": ["EMAIL", "KAKAO"]
}
```

- 이메일이 있으면 이메일 주소를 표시한다.
- `login_methods`는 `EMAIL`, `KAKAO`, `NAVER`, `GOOGLE`, `APPLE` 중 하나 이상이다.
- 표시 문구는 각각 `이메일로 로그인`, `카카오로 로그인`, `네이버로 로그인`, `Google로 로그인`, `Apple로 로그인`을 사용한다.
- 카카오·네이버·구글·애플의 외부 계정 식별자나 소셜 ID는 화면에 표시하지 않는다.
