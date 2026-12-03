# 이벤트 제안 이후 FE 라우팅 기준

이 문서는 이벤트 제안 후 자동 승인, 경량 숙의, 일반 숙의 화면 이동 기준을 정리한다.

## 핵심 원칙

FE는 이벤트 제안 이후 최종 화면 이동을 `proposal_check_status`나 `peer_endorsement_status`만으로 판단하지 않는다.

최종 이동 기준은 아래 필드를 우선 사용한다.

| API | 우선 사용할 필드 | 용도 |
|---|---|---|
| `GET /api/events/{event_id}/proposal-check` | `effective_event_status`, `next_step`, `next_step_endpoint` | 제안 결과 화면에서 다음 단계 판단 |
| `GET /api/events/{event_id}/risk-analysis-result` | `next_step`, `next_step_endpoint`, `next_step_method` | 안전 점수 확인 후 다음 화면 이동 |
| `GET /api/events/{event_id}` 또는 목록 응답 | `next_step`, `post_event_action` | 상세/나의 활동/라이브 카드 버튼 판단 |

## 안전 점수 표시 — 2026-10-06

리스크 분석 결과 화면의 점수 카드에 다음을 적용합니다.

| 화면 요소 | FE 표시 기준 |
|---|---|
| 기존 `RISK SCORE` 제목 | `안전점수` |
| 원형 점수·게이지 값 | API의 `display_score` 그대로 사용 |
| 점수 아래 안내 | `*점수가 높을수록 위험도가 낮음` |

`GET /api/events/{event_id}/risk-analysis-result`의 `display_score`와 `safety_score`는 안전 점수이며 `100 - risk_score`입니다. API는 이미 이 값을 제공하므로 FE에서 `100 - display_score`로 다시 뒤집지 마세요. 현재 화면이 `risk_score`에 연결되어 있다면 `display_score`로 바꿉니다. 이미 `display_score`를 사용한다면 숫자는 유지하고 제목·안내만 바꿉니다. 내부 `risk_score`와 `risk_class`, 할인 산식 및 자동허가·조정 라우팅은 변경하지 않습니다.

응답 예:

```json
{
  "risk_score": 35.0,
  "safety_score": 65.0,
  "display_score": 65.0
}
```

위 응답은 `65점`으로 표시합니다. 화면 이미지에 `RISK SCORE`라고 적혀 있어도 어떤 응답 필드에 연결됐는지는 이미지로 확정할 수 없습니다. FE의 바인딩을 기준으로 판단해 주세요. 높을수록 낮은 위험도를 뜻하며 자동허가 확률을 나타내는 값은 아닙니다.

## `risk-analysis-result` 이후 이동 규칙

`GET /api/events/{event_id}/risk-analysis-result` 응답을 받은 뒤에는 `next_step` 기준으로 이동한다.

| `next_step` | 의미 | FE 동작 | `next_step_endpoint` 예시 |
|---|---|---|---|
| `PAYMENT` | 자동 승인, 결제 가능 | 결제 생성/진입 화면으로 이동 | `/api/payments/events/{event_id}` |
| `LIGHT_REVIEW` | 경량 숙의 필요 | 일반 숙의 API를 호출하지 말고 경량 숙의 제안서 보기/검토 화면으로 이동 | `/api/deliberations/events/{event_id}/light-review/proposal-view` |
| `GENERAL_DELIBERATION` | 일반 숙의 필요 | 이때만 `POST /api/deliberations` 호출 | `/api/deliberations` |
| `DELIBERATION_IN_PROGRESS` | 일반 숙의 이미 진행 중 | 기존 일반 숙의 상세/진행 화면으로 이동 | `/api/deliberations/events/{event_id}` |
| `POST_EVENT` | 이벤트 종료 후 액션 필요 | `post_event_action` 또는 완료 후 액션 기준으로 리뷰/증빙/영수증 화면 이동 | 없음 |
| `NONE` | 다음 액션 없음 | 버튼 비활성 또는 상태 표시 | 없음 |

## 주의할 점

| 잘못된 판단 | 문제 | 올바른 판단 |
|---|---|---|
| `proposal_check_status=AUTO_PASS`면 무조건 결제 | High Risk에서는 일반 숙의로 상향될 수 있음 | `effective_event_status` 또는 `next_step` 사용 |
| `peer_endorsement_status=PENDING`이면 일반 숙의 | 경량 숙의용 내부 row가 있을 때 오인 가능 | 일반/경량 분기는 `next_step` 사용 |
| 경량 숙의에서도 `POST /api/deliberations` 호출 | 일반 숙의 화면으로 잘못 이동하거나 `LIGHT_DELIBERATION_REVIEW_REQUIRED` 응답 발생 | `LIGHT_REVIEW`면 `next_step_endpoint`의 경량 숙의 화면으로 이동 |

`proposal_check_status=AUTO_PASS`인 Low/Medium Risk 이벤트는 결제 가능 상태(`risk_completed`)로 처리한다.
단, 공간 규칙의 운영 승인 방법이 `CONDITIONAL_CHECK`이면 자동허가 조건이어도 경량 숙의(`light_deliberation_required`)로 상향하고, `DELIBERATION_REQUIRED`이면 일반 숙의(`need_deliberation`)로 상향한다.
`risk_assess_result.risk_class=High`일 때도 일반 숙의(`need_deliberation`)로 상향한다.

## Trust Check 표시값

`proposal_check_result.items[].details`는 응답 시점에 현재 `locale`의 화면용 텍스트 값으로 정규화된다. 객체 키와 JSON 타입은 기존과 동일하게 유지하며, 문자열 코드값만 번역한다. 원본 판정 코드값은 `raw_details`에 보존한다.

| 필드 | 용도 |
|---|---|
| `details` | 기존 화면 표시용 필드. 키와 JSON 타입은 유지하고 문자열 코드값만 지역화. 예: `"approval_method": "자동 승인"`, `"time_matched": true` |
| `raw_details` | 코드 기반 원본 판정값. 예: `"approval_method": "IMMEDIATE"` |
| `display_details` | 라벨/표시값을 배열로 써야 하는 신규 화면용 보조 필드 |

`GET /api/events/{event_id}/proposal-check` 및 경량/일반 숙의 상세 응답에서 `locale=ko`이면 한국어, `locale=en`이면 영어 표시값을 반환한다. 예: `time_matched: true` 대신 `운영 시간 일치 여부: 일치`, `force_min_level: LIGHT_DELIBERATION` 대신 `최소 조정 단계: 간단 조정`을 표시한다.

## FE 구현 예시

```ts
type NextStep =
  | 'PAYMENT'
  | 'LIGHT_REVIEW'
  | 'GENERAL_DELIBERATION'
  | 'DELIBERATION_IN_PROGRESS'
  | 'POST_EVENT'
  | 'NONE';

function routeAfterRiskAnalysis(result: {
  event_id: number;
  next_step: NextStep;
  next_step_endpoint?: string | null;
  next_step_method?: 'GET' | 'POST' | 'PATCH' | null;
}) {
  switch (result.next_step) {
    case 'PAYMENT':
      return openPayment(result.event_id);
    case 'LIGHT_REVIEW':
      return openLightReviewProposal(result.event_id);
    case 'GENERAL_DELIBERATION':
      return createGeneralDeliberation(result.event_id);
    case 'DELIBERATION_IN_PROGRESS':
      return openGeneralDeliberation(result.event_id);
    case 'POST_EVENT':
      return openPostEventAction(result.event_id);
    default:
      return showCurrentStatusOnly();
  }
}
```
