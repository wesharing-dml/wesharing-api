# 이벤트 정보 ↔ SLM Risk/Assess 요청 매핑

FE에서 받는 이벤트 필드와 SLM `POST /api/risk/assess` 요청 body를 매칭한 결과.

## 1. FE → 우리 (EventProposalRequest / Event 저장)

| FE 필드 | 우리 스키마/DB | 비고 |
|--------|----------------|-----|
| activity_date | ✅ activity_date | YYYY-MM-DD |
| time_slots | ✅ time_slots | 배열, optional |
| title | ✅ title | |
| expected_participants | ✅ expected_participants | |
| purpose | ✅ purpose | optional |
| categories | ✅ categories | 배열, optional |
| space_id | ✅ space_id | 우리 DB 공간 PK, risk 요청 시 space 식별에 사용 |

**결론:** FE에서 받는 7개 필드는 모두 우리 요청 스키마·Event 테이블에 있음. 빠진 것 없음.

---

## 2. 우리 → SLM Risk/Assess Body

요청 본문 형식: `{ "event": { ... }, "space": { "space_id": <id> } }`

### event 객체

| SLM 기대 필드 | 우리 전송값 | 출처 (FE) |
|-------------------|------------|-----------|
| activity_date | ✅ request.activity_date | FE activity_date |
| categories | ✅ request.categories or [] | FE categories |
| expected_participants | ✅ request.expected_participants | FE expected_participants |
| purpose | ✅ request.purpose or "" | FE purpose |
| time_slots | ✅ request.time_slots or [] | FE time_slots |
| title | ✅ request.title | FE title |

### space 객체

| SLM 기대 필드 | 우리 전송값 | 비고 |
|-------------------|------------|-----|
| space_id | ✅ space.space_id | 우리 테이블 spaces.space_id (외부 API 요청 시 사용) |

**결론:** SLM 예시 body에 있는 event/space 필드는 모두 우리가 채워서 보냄. FE에서 받은 이벤트 정보 중 risk에 넘기는 항목에서 빠진 것 없음.

---

## 3. 정리

- **FE → 우리:** 받은 7개 필드 모두 저장·사용. 누락 없음.
- **우리 → SLM:** 예시 body의 `event.*`, `space.space_id` 모두 매핑되어 전송. 누락 없음.
- **추가로 보낼 수 있는 것:** 현재 SLM 예시에 없는 필드(예: proposer_id, space_id 우리 PK 등)는 요구사항 생기면 그때 추가하면 됨.

매핑 코드: `app/routes/events.py` 내 `event_payload` 구성부 및 `risk_space_id` 결정부.
