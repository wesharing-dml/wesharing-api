# 푸시 알림 플로우

현재 푸시 알림 구조는 크게 4단계로 나뉜다.

## 1. 디바이스 토큰 등록

- FE는 로그인 후 `POST /api/notifications/push-token`으로 FCM 토큰을 등록한다.
- 백엔드는 `user_push_tokens`에 `fcm_token`, `platform`, `device_id`, `app_version` 등을 저장한다.

## 2. 알림 적재

- 어떤 기능에서 사용자에게 알림을 보내야 하면, 바로 FCM을 호출하지 않고 먼저 `push_notifications`에 적재한다.
- 이 테이블에는 아래 정보가 들어간다.
  - `notification_type`
  - `title`, `body`
  - `target_endpoint`, `target_method`, `target_params`
  - `payload`
  - `delivery_status`, `is_read`

## 3. FCM 전송

- `dispatch_pending_push_notifications(...)`가 `QUEUED` 상태 알림을 읽는다.
- 해당 사용자에게 활성화된 `user_push_tokens`를 조회한다.
- FCM 설정이 없으면 전송하지 않고 큐를 유지한다.
- FCM 설정이 완료되면 멀티캐스트 전송을 시도한다.
- 결과에 따라 `delivery_status`, `sent_at`, `last_error`를 갱신한다.

## 4. FE 화면 이동

- FE는 `GET /api/notifications/me`로 내 알림 목록을 조회한다.
- 각 알림에는 `notification_type`과 `target_endpoint`가 포함된다.
- FE는 이 정보를 보고 어떤 화면을 열어야 하는지 판단하고, 필요하면 `target_endpoint`를 다시 호출해 상세 데이터를 그린다.
- 사용자가 확인한 알림은 `PATCH /api/notifications/{notification_id}/read`로 읽음 처리한다.
