# docs

## 설치·운영

- **화이트라벨 배포본 안내**: `whitelabel/README.md` — 설치 절차, 브랜드 설정, 약관 교체.
- **환경변수 템플릿**: `whitelabel/partner.env.example`

## 기능 흐름

- **공간 등록·규칙 등록 플로우**: `space_registration_rules_flow.md` — `status / registration_stage / is_active` 기준 저장 흐름.
- **이벤트 제안 이후 FE 라우팅 기준**: `event_fe_routing_guide.md` — 자동 승인·경량 숙의·일반 숙의 화면 이동 기준.
- **푸시 알림 플로우**: `push_notification_flow.md` — FCM 토큰 등록, 알림 적재, 전송, FE 화면 이동.
- **공간 사용 후 복원 이미지 AI 검토**: `space_condition_image_review.md`
- **리스크 스코어 계산 로직**: `risk_score_calculation_tables.md`
- **이벤트 정보 ↔ Risk/Assess 요청 매핑**: `event_risk_request_mapping.md`

## API 연동

- **약관·룰 변경 알림 FE 연동**: `fe_policy_terms_and_rule_notifications_guide.md`
- **사용자 매뉴얼 조회·다운로드 API**: `manuals_api.md`
- **카카오 로그인 설정**: `kakao_login_integration.md`
- **에러 코드 목록**: `error_codes.csv` — `code`, 안내 문구, HTTP 상태 코드.
