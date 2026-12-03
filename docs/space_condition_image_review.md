# 공간 사용 후 복원 이미지 AI 검토 연동

## 적용 범위

- 이벤트 종료 후 이벤트 제안자가 `POST/PATCH /api/events/{event_id}/review`로 첨부한
  공간 복원 사진을 SLM 서비스에 전달한다. 이벤트 제안자에게는 별도 체크아웃 절차를 요구하지 않는다.
- AI 결과는 공간 제공자의 검토 보조 자료이며, 자동 승인·거절·환불·보증금 차감에는 사용하지 않는다.
- 이전의 공간 등록 기준 이미지 대비 유사도 비교는 신규 체크아웃에서 수행하지 않는다.
- 기존 `similarity_*` 응답 필드는 앱 호환을 위해 유지하지만 신규 제출 건에서는 `similarity_check_status: "SKIPPED"`으로 반환한다.

## 제안자 리뷰 제출 API

`POST /api/events/{event_id}/review`

수정 시에는 `PATCH /api/events/{event_id}/review`를 사용한다.

- `multipart/form-data`
- `data`: `EventReviewCreateRequest` 또는 `EventReviewUpdateRequest` JSON 문자열
- `review_image_files`: 공간 복원 사진 파일 배열
- 이벤트 제안자 사진이 2장 이상이면 AI 검토를 실행한다. 현재 리뷰 최대 업로드 수는 5장이다.
- 참여자 리뷰 및 참여자 체크아웃 사진은 각각의 리뷰/증빙으로 보관되지만 SLM 공간 상태 검토 대상은 아니다.

사진이 없거나 1장이면 리뷰는 정상 저장하고 `space_condition_review.status: "NOT_REQUESTED"`로 반환한다.

## SLM 호출

BE는 이미지 업로드 후 아래 요청을 서버 간 호출한다. FE는 SLM을 직접 호출하지 않는다.

체크아웃 원본은 비공개 S3 객체이므로, BE가 SLM 호출에만 15분 유효한
다운로드 presigned URL을 생성해 사용한다. 이 URL은 DB나 FE 응답에 저장하지 않으며,
기존 `checkout_images[].url` 응답 형식은 변경되지 않는다.

`POST /api/image/space-condition-review`

```json
{
  "image_urls": [
    "https://.../post-use-1.jpg",
    "https://.../post-use-2.jpg"
  ]
}
```

SLM 오류 또는 응답 형식 오류 시 리뷰 저장은 실패시키지 않는다. 리뷰의 `space_condition_review.status`를 `FAILED`로 저장하고 공간 제공자가 직접 검토할 수 있게 한다.

SLM의 화면 노출용 자연어 필드는 한 번의 분석 결과에 한국어와 영어를 함께 저장한다. FE는 사용자 언어에 따라 `ko` 또는 `en`을 선택해 표시한다. `overall_result`, `status`, boolean, 이미지 URL, 인덱스는 기존 코드값·타입을 유지한다.

## 조회 API와 응답

- `GET /api/events/{event_id}/completion-review`
- `POST/PATCH /api/events/{event_id}/review` 응답

제안자 리뷰는 `space_condition_review`에 아래 결과를 반환한다. 완료 확인 화면에서는
`proposer_space_review.review.space_condition_review`이 canonical 경로다. 기존 앱 호환을 위해
`checkout.condition_review` 및 `checkout_submissions[].condition_review`에도 같은 결과를 함께 반환한다.

```json
{
  "status": "COMPLETED",
  "overall_result": "CHECK_REQUIRED",
  "summary": {
    "ko": "일부 잔여 물품이 확인됩니다.",
    "en": "Some leftover items were found."
  },
  "image_suitability": {
    "status": "PARTIALLY_SUITABLE",
    "analyzable": true,
    "quality_issues": [{"ko": "일부 이미지가 어둡습니다.", "en": "Some images are dark."}],
    "coverage_issues": []
  },
  "condition_results": {
    "organization": {"status": "NO_ISSUE", "description": {"ko": "대체로 정돈되어 있습니다.", "en": "The space is generally organized."}},
    "cleanliness": {"status": "ISSUE_DETECTED", "description": {"ko": "바닥 청소를 확인해 주세요.", "en": "Please check the floor cleaning."}},
    "left_items": {"status": "UNDETERMINED", "description": {"ko": "확인이 필요합니다.", "en": "Verification is needed."}},
    "damage_suspected": {"status": "UNDETERMINED", "description": {"ko": "확인이 필요합니다.", "en": "Verification is needed."}}
  },
  "image_findings": [{
    "image_index": 0,
    "image_url": "https://.../post-use-1.jpg",
    "suitability": "SUITABLE",
    "issues": [],
    "findings": [{"ko": "테이블이 정돈되어 있습니다.", "en": "The table is organized."}]
  }],
  "provider_check_items": [{"ko": "바닥 상태를 확인해 주세요.", "en": "Please check the floor condition."}],
  "conflicting_findings": false,
  "analyzed_at": "2026-08-27T00:00:00"
}
```

상태:

- `NOT_REQUESTED`: 제안자 리뷰 사진이 없거나 1장인 경우
- `COMPLETED`: SLM 분석 결과 저장 완료
- `FAILED`: AI 호출 또는 응답 검증 실패. 화면에 실패 안내와 수동 검토를 표시

SLM 다국어 배포 전의 과거 문자열 결과도 조회 시 `{ "ko": "...", "en": "..." }`로 정규화한다. 이 경우 두 값은 동일할 수 있으며, 신규 분석부터 SLM이 제공하는 실제 번역문을 저장한다.

## 공간 제공자 최종 결정

`PATCH /api/events/{event_id}/completion-review`

공간 제공자만 호출한다. 새 화면은 아래 두 값으로 최종 결정을 저장한다.

```json
{
  "decision": "APPROVED",
  "comment": "정리 상태를 확인했습니다."
}
```

또는:

```json
{
  "decision": "REJECTED",
  "comment": "현장 정리 상태를 추가로 확인해야 합니다."
}
```

기존 `FACT_MATCHED`, `SUPPLEMENT_REQUIRED`, `ADDITIONAL_REVIEW_REQUIRED` 값은 과거 앱과 데이터 호환을 위해 계속 허용한다. 정책 문서 범위에 맞춰 `REJECTED`에 대한 자동 환불·보증금 차감·패널티 처리에는 연결하지 않는다.
