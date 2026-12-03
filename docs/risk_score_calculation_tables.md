# 리스크 스코어 계산 로직 (표)

**공식:** `Risk Score = Space Risk(0~50) + Event Risk(0~50) = 0~100`

---

## 1. 전체 구분 요약

| 구분 | 항목 | 최대 점수 | 입력 출처 |
|------|------|-----------|-----------|
| **Space Risk** | S1 위치·접근성 | 15 | 공간 등록 정보 |
| | S2 구조·설비 | 12 | 공간 등록 정보 |
| | S3 수용·대피 | 10 | 공간 등록 정보 |
| | S4 운영·이력 | 13 | 공간 등록 정보 |
| **Event Risk** | E1 활동 강도 | 15 | 이벤트 제안(categories, purpose) |
| | E2 규모·장비 | 12 | 이벤트 제안(expected_participants) vs 공간(max_capacity) |
| | E3 시간·지속 | 8 | 이벤트 제안(time_slots) |
| | E4 참여자 구성 | 5 | (현재 기본 0) |
| | E5 공간 충돌 | 10 | 이벤트 제안 vs 공간 규칙(admin_rules, norms) |

---

## 2. Space Risk (0~50) — 공간 등록 정보 기준

### 2.1 S1 위치·접근성 (최대 15점)

| 공간 필드 | 조건 | 가산 점수 |
|-----------|------|-----------|
| `land_use_type` | RESIDENTIAL_SENSITIVE | +8 |
| | MIXED | +4 |
| `neighbor_sensitivity` | HIGH | +7 |
| | MEDIUM | +3 |

### 2.2 S2 구조·설비 (최대 12점)

| 공간 필드 | 조건 | 가산 점수 |
|-----------|------|-----------|
| `space_type` | "옥상" 또는 "야외" 포함 | +4 |
| `safety_equipment_level` | LOW | +5 |
| | BASIC | +2 |
| `fire_ventilation_level` | RISK | +5 |
| | NORMAL | +2 |

### 2.3 S3 수용·대피 (최대 10점)

| 조건 | 가산 점수 |
|------|-----------|
| max_capacity ≤ 0 (미설정) | +5 |
| 수용밀도(max_capacity / area_size) > 0.5 | +6 |
| 수용밀도 > 0.2 | +3 |

### 2.4 S4 운영·이력 (최대 13점)

| 조건 | 가산 점수 |
|------|-----------|
| complaint_count_in_12m ≥ 3 또는 incident_count_in_12m ≥ 3 | +13 |
| complaint_count_in_12m ≥ 1 또는 incident_count_in_12m ≥ 1 | +6 |

---

## 3. Event Risk (0~50) — 이벤트 제안 + 규칙 매칭

### 3.1 E1 활동 강도 (최대 15점) — categories, purpose 키워드

| 위험도 | 키워드 예시 | 키워드 1개당 가산 |
|--------|-------------|-------------------|
| **고위험** | 화기, 바베큐, 파티, 공연, 음주, 요리, 취사, 불꽃, 캠프파이어, 전기용품, 대형장비, 스포츠, 운동회 | +6 |
| **중위험** | 미팅, 회의, 스터디, 전시, 워크숍, 세미나, 휴식, 독서 | +2 |

(문자열에 해당 키워드가 **포함**되면 가산, 최대 15점 상한)

### 3.2 E2 규모·장비 (최대 12점) — 예상 인원 vs 공간 수용

| 조건 | 점수 |
|------|------|
| 공간 max_capacity 없음 | min(12, expected_participants ÷ 5) |
| 초과 비율 ≥ 50% | 12 |
| 초과 비율 ≥ 20% | 8 |
| 초과 비율 > 0% | 4 |
| 인원 ≤ 수용, 50명 이상 | 4 |
| 인원 ≤ 수용, 20명 이상 | 2 |
| 그 외 | 0 |

### 3.3 E3 시간·지속 (최대 8점) — time_slots 파싱

| 시간대 조건 (시) | 가산 점수 |
|------------------|-----------|
| 시작 ≥ 22 또는 종료 ≥ 23 (심야) | +6 |
| 시작 ≥ 18 또는 종료 ≥ 22 (저녁) | +3 |

(여러 슬롯이면 합산, 최대 8점 상한)

### 3.4 E4 참여자 구성 (최대 5점)

| 비고 |
|------|
| 현재 제안서에 참여자 구성 필드 없음 → **0점** |

### 3.5 E5 공간 충돌 (최대 10점) — 이벤트 vs 공간 규칙

| 비교 | 공간 쪽 | 이벤트 쪽 | 충돌 시 가산 |
|------|---------|-----------|--------------|
| **인원** | space.max_capacity, admin_rules.capacity | expected_participants | 초과 시 +4 (공간 기준), +3 (규칙 기준) |
| **소음** | admin_rules.noise에 "조용"/"소음", norms(조용·소음) | categories·purpose에 파티/공연/음악/바베큐/화기 | +3 (규칙), +2 (규범) |
| **식음료** | admin_rules.food_beverage_cost·food에 "금지"/"제한", norms(요리·취사·음식) | categories·purpose에 요리/취사/바베큐/음식/식사/화기 | +3 (규칙), +2 (규범) |

(각 충돌 유형별로 한 번씩 가산, 합계 최대 10점 상한)

---

## 4. 총점 → 위험 등급과 안전 점수 표시

- **risk_score**: 공간 리스크 0~50 + 이벤트 리스크 0~50, 총 0~100. 높을수록 위험도가 높으며 내부 등급 판정에 사용합니다.
- **safety_score**: `100 - risk_score`. 높을수록 위험도가 낮습니다.
- **display_score**: 화면 표시용 안전 점수. 화면 제목은 `안전점수`, 하단 안내는 `*점수가 높을수록 위험도가 낮음`입니다.

| risk_score | risk_class | 최종 진행에 반영하는 방식 |
|---|---|---|
| 0 이상, 40 이하 | Low | 정책 검토 결과의 진행 단계를 유지 |
| 40 초과, 70 이하 | Medium | 정책 검토 결과의 진행 단계를 유지. 정책 자동 통과이면 바로 결제 가능 |
| 70 초과, 100 이하 | High | 함께조정으로 상향 |

공간 규칙의 조건부 승인·명시적 예외 승인 등 정책 검토 결과도 함께 적용합니다. 안전 점수가 높더라도 해당 조건이 있으면 간단·함께조정이 필요할 수 있으며, 점수는 자동허가 확률이 아닙니다. FE 이동 판단은 `next_step` 및 `effective_event_status`를 사용합니다.

2026-10-06: 이전 문서의 안전 점수 81점 이상을 자동허가 기준으로 삼는 표는 현재 구현과 달라 수정했습니다. 이번 수정은 문서 정정이며 계산식·승인 조건을 변경하지 않습니다.

---

## 5. 데이터 출처 정리

| 항목 | 공간(Space) | 이벤트 제안(EventProposalRequest) |
|------|-------------|-----------------------------------|
| 위치·민감도 | land_use_type, neighbor_sensitivity | — |
| 구조·설비 | space_type, safety_equipment_level, fire_ventilation_level | — |
| 수용·면적 | max_capacity, area_size | expected_participants |
| 이력 | complaint_count_in_12m, incident_count_in_12m | — |
| 활동 성격 | — | categories, purpose |
| 시간대 | — | time_slots |
| 규칙 매칭 | space_rule_sets.admin_rules, norms | categories, purpose, expected_participants |
