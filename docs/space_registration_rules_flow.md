# 공간 등록·규칙 등록 플로우

현재 백엔드 기준으로 공간 등록과 규칙 등록은 서로 분리된 두 엔드포인트 흐름으로 동작한다.

## 핵심 원칙

- 공간 테이블 `spaces`는 `status`만 가진다.
- `spaces.status` 값은 `draft`, `completed` 두 가지만 사용한다.
- 공간 등록 API에서 `status=completed`를 보내더라도, 규칙이 최종 활성화되기 전까지 실제 `spaces.status`는 `draft`로 유지된다.
- 규칙 테이블 `space_rule_sets`는 `status`, `registration_stage`, `is_active`를 가진다.
- 공간 1건당 규칙도 1건만 가진다. 즉 `space.id` 기준으로 규칙은 1:1이다.
- `space_rule_sets.status` 값은 `draft`, `completed` 두 가지만 사용한다.
- `registration_stage`는 FE가 마지막으로 저장한 규칙 등록 화면 enum을 그대로 저장한다.
- `is_active=true`가 오면 규칙과 공간의 상태를 둘 다 `completed`로 맞춘다.

## registration_stage enum

| 값 | 의미 |
|---|---|
| `space_category` | 공간 유형/카테고리 |
| `operation_policy` | 기본 운영 방식 |
| `capacity_setting` | 수용 인원 |
| `group_setting` | 이용 집단/대상 |
| `time_setting` | 시간·소음 관련 설정 |
| `management_setting` | 관리 및 정비 |
| `pricing_setting` | 비용/보증금 |
| `outcome_setting` | 아웃컴/운영 의도 |
| `final_review` | 최종 확인 |

## API 흐름

### 1. 공간 등록 시작

- FE가 `POST /api/spaces`를 호출한다.
- 백엔드는 `Space` 레코드를 새로 만들고 `id`를 반환한다.
- 이 시점의 실제 `spaces.status`는 항상 `draft`다.

### 2. 공간 등록 이어쓰기

- FE는 반환받은 `id`로 `PATCH /api/spaces/{id}`를 반복 호출한다.
- 보낸 필드만 반영한다.
- `request.status=draft`면 임시저장으로 처리한다.
- `request.status=completed`면 공간 필수값 검증 후 저장하고, 외부 공간 API 연동을 시도한다.
- 그래도 실제 `spaces.status`는 규칙 최종 완료 전까지 `draft`다.

### 3. 규칙 등록 저장

- FE는 `POST /api/spaces/{id}/rules`를 호출한다.
- `registration_stage`에 현재 완료한 화면 값을 넣어 보낸다.
- `status=draft`, `is_active=false`로 보내면 해당 공간의 규칙 1건을 이어서 저장한다.
- 이때 `space_rule_sets.status`는 `draft`, `spaces.status`도 `draft`다.

### 4. 규칙 최종 완료

- FE가 같은 엔드포인트에 `is_active=true`로 보낸다.
- 백엔드는 해당 공간의 규칙 1건을 최종 활성화 상태로 저장한다.
- 동시에 `space_rule_sets.status=completed`, `spaces.status=completed`로 갱신한다.

### 5. 완료 후 규칙 변경 이력

- 이미 `is_active=true`이고 공간도 `completed`인 규칙이 이후 수정되면, 변경 전/후 값이 히스토리로 저장된다.
- 히스토리 테이블은 규칙 테이블과 N:1 관계다.
- 변경 이력은 `GET /api/spaces/{id}/rules/history`로 최신순 조회할 수 있다.
- 각 이력에는 어떤 필드가 바뀌었는지 `before`, `after` JSON이 들어간다.
