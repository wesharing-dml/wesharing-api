from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


EVENT_PAYMENT_STATUS_VALUES = (
    "DRAFT",
    "PAYMENT_CREATED",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
)

EVENT_PAYMENT_STEP_VALUES = (
    "payment_review",
    "operation_checklist",
    "breakdown_review",
    "covenant_signature",
    "external_payment",
    "payment_detail",
)

EVENT_PAYMENT_TERM_CATEGORY_VALUES = (
    "PRICING_INFO",
    "OPERATION_CHECKLIST",
    "EVENT_COVENANT",
)


class EventPaymentQuoteResponse(BaseModel):
    base_amount: float = Field(..., description="공간 요금과 이벤트 시간대를 기준으로 계산한 러프 기본 금액")
    level_discount_rate: float = Field(..., description="사용자 레벨 할인율(%)")
    level_discount_rate_ratio: Optional[float] = Field(None, description="사용자 레벨 할인율 비율값. 2%는 0.02")
    level_discount_rate_label: Optional[str] = Field(None, description="화면 표시용 사용자 레벨 할인율. 예: 2%")
    level_discount_amount: float = Field(..., description="커뮤니티 레벨 혜택 금액")
    risk_surcharge_rate: float = Field(..., description="이벤트 리스크 결과를 참고한 러프 추가요율(%)")
    risk_surcharge_rate_ratio: Optional[float] = Field(None, description="리스크 추가요율 비율값. 2%는 0.02")
    risk_surcharge_rate_label: Optional[str] = Field(None, description="화면 표시용 리스크 추가요율. 예: 2%")
    risk_surcharge_amount: float = Field(..., description="리스크 추가 요금")
    risk_reduction_discount_amount: float = Field(
        0,
        description="위험 점수에 따른 할인 금액. 기존 expected_credit_amount와 동일한 값이며, 초기 리스크 추가요금과 잔여 리스크 추가요금의 차액입니다.",
    )
    community_operation_fee_rate: float = Field(..., description="커뮤니티 운영비 러프 요율(%)")
    community_operation_fee_rate_ratio: Optional[float] = Field(None, description="커뮤니티 운영비 요율 비율값. 14%는 0.14")
    community_operation_fee_rate_label: Optional[str] = Field(None, description="화면 표시용 커뮤니티 운영비 요율. 예: 14%")
    community_operation_fee_amount: float = Field(..., description="커뮤니티 운영비")
    expected_credit_amount: float = Field(..., description="위험 점수에 따른 할인 적용 금액. 하위 호환을 위해 기존 예방 크레딧 필드명을 유지합니다.")
    deposit_amount: float = Field(..., description="보증금 금액(미적용 시 0)")
    final_amount: float = Field(..., description="현재 단계에서 FE에 보여줄 러프 최종 결제 금액")
    currency: str = Field(..., description="통화 코드")
    risk_label: Optional[str] = Field(None, description="이벤트 리스크 라벨 요약")
    note: Optional[str] = Field(None, description="현재 러프 계산 방식 안내")
    refund_policy_summary: Optional[str] = Field(None, description="환불/취소 정책 안내 문구")
    breakdown: "EventPaymentBreakdown" = Field(..., description="화면 표시에 바로 쓸 수 있는 세부 내역")


class EventPaymentBreakdownAmount(BaseModel):
    rate: Optional[float] = Field(None, description="요율(%)")
    rate_ratio: Optional[float] = Field(None, description="요율 비율값. 14%는 0.14")
    rate_label: Optional[str] = Field(None, description="화면 표시용 요율. 예: 14%")
    amount: float = Field(..., description="금액")
    label: Optional[str] = Field(None, description="라벨")
    status: Optional[str] = Field(None, description="적용 상태")


class EventPaymentBreakdown(BaseModel):
    duration_hours: float = Field(..., description="예상 이용 시간(시간)")
    duration_days: int = Field(1, description="이벤트 이용 일수. activity_date~activity_end_date를 포함 일수로 계산합니다.")
    expected_participants: int = Field(..., description="예상 참여 인원")
    level_discount: EventPaymentBreakdownAmount
    risk_surcharge: EventPaymentBreakdownAmount
    community_operation_fee: EventPaymentBreakdownAmount
    platform_operation_fee: Optional[EventPaymentBreakdownAmount] = None
    community_contribution: Optional[EventPaymentBreakdownAmount] = None
    expected_credit: EventPaymentBreakdownAmount
    risk_reduction_discount: Optional[EventPaymentBreakdownAmount] = Field(
        None,
        description="위험 점수에 따른 할인 표시용 항목. expected_credit와 동일 금액을 신규 명칭으로 제공합니다.",
    )
    risk_reduction: Optional[Dict[str, Any]] = Field(
        None,
        description=(
            "위험 점수에 따른 할인 산정 근거. initial_risk_score/level, risk_reduction_score, "
            "residual_risk_score/level, actions를 포함합니다."
        ),
    )
    deposit: EventPaymentBreakdownAmount
    final_amount: float = Field(..., description="최종 결제 금액")


class EventPaymentTermResponse(BaseModel):
    id: int
    term_key: str = Field(..., description="클라이언트가 체크 상태를 매핑할 수 있는 고정 키")
    category: str = Field(..., description="PRICING_INFO | OPERATION_CHECKLIST | EVENT_COVENANT")
    title: str
    content: str
    is_required: bool
    sort_order: int
    metadata: Optional[Dict[str, Any]] = None

    class Config:
        from_attributes = True


class EventPaymentTermsResponse(BaseModel):
    event_id: int
    event_participant_id: Optional[int] = None
    pricing_terms: List[EventPaymentTermResponse]
    operation_check_terms: List[EventPaymentTermResponse]
    covenant_terms: List[EventPaymentTermResponse]
    quote: EventPaymentQuoteResponse


class EventPaymentQuoteResponseBody(BaseModel):
    event_id: int
    event_participant_id: Optional[int] = None
    quote: EventPaymentQuoteResponse


class EventPaymentOperationCheckRequest(BaseModel):
    term_id: int = Field(..., description="GET terms 응답으로 받은 체크 항목 ID")
    checked: bool = Field(..., description="사용자가 해당 운영 준비 점검 항목을 확인했는지 여부")


class EventPaymentOperationCheckItem(BaseModel):
    term_id: int = Field(..., description="운영 점검 항목 term_id")
    checked: bool = Field(..., description="체크 여부")


class EventPaymentPatchRequest(BaseModel):
    current_step: Optional[str] = Field(
        None,
        description=(
            "현재 결제 화면 단계. "
            "payment_review | operation_checklist | breakdown_review | covenant_signature | external_payment | payment_detail"
        ),
    )
    self_assessment_credit_opt_in: Optional[bool] = Field(
        None,
        description="위험 점수에 따른 할인 안내 영역의 self-assessment 항목을 사용자가 켰는지 여부",
    )
    peer_verification_credit_opt_in: Optional[bool] = Field(
        None,
        description="위험 점수에 따른 할인 안내 영역의 peer 보증 항목을 사용자가 켰는지 여부",
    )
    signature_file_key: Optional[str] = Field(
        None,
        description="서명이미지 업로드 후 저장한 파일 key. 업로드는 기존 /api/files presigned URL 흐름을 사용",
    )
    submit_for_payment: Optional[bool] = Field(
        None,
        description="true면 결제 제출 조건 검증(서명 이미지 포함) 후 PAYMENT_CREATED 상태로 전환",
    )
    external_payment_method: Optional[str] = Field(
        None,
        description="외부 결제 수단(CARD, VIRTUAL_ACCOUNT, TRANSFER 등). submit_for_payment=true 시 사용",
    )


class EventPaymentConfirmRequest(BaseModel):
    payment_key: str = Field(..., description="PG사 결제 키")


class EventPaymentBypassCompleteRequest(BaseModel):
    reason: Optional[str] = Field(
        None,
        description="[임시/웹 해외 시연 전용 - 일반 앱 사용 금지] 결제 우회 완료 처리 사유. 예: overseas_web_demo_payment_not_integrated",
    )
    signature_file_key: Optional[str] = Field(
        None,
        description="웹에서 서명 파일이 있으면 전달. 없으면 서버가 demo placeholder key를 저장합니다.",
    )
    external_payment_code: Optional[str] = Field(
        None,
        description="더미 외부 결제 코드. 없으면 BYPASS-{payment_id} 형식으로 생성합니다.",
    )
    issue_usage_proof: bool = Field(
        True,
        description="true면 기존 결제완료 플로우와 동일하게 계약/사용증명 발급을 실행합니다.",
    )


class EventPaymentSpaceImageAsset(BaseModel):
    type: str = Field(..., description="이미지 자산 타입(기본: image)")
    key: str = Field(..., description="S3 파일 key")
    url: Optional[str] = Field(None, description="공개 접근 URL(설정 시)")


class EventPaymentEventSummary(BaseModel):
    event_id: int
    title: str
    activity_date: str
    time_slots: List[str] = Field(default_factory=list)
    expected_participants: int
    space_id: int
    space_name: str
    space_address: str
    space_images: List[EventPaymentSpaceImageAsset] = Field(default_factory=list, description="공간 대표/추가 이미지 목록")
    space_image: Optional[str] = None


class EventPaymentResponse(BaseModel):
    id: int
    event_id: int
    event_participant_id: Optional[int] = None
    user_id: int
    payment_reference: str
    status: str = Field(..., description="DRAFT | PAYMENT_CREATED | COMPLETED | FAILED | CANCELLED")
    current_step: str = Field(
        ...,
        description="payment_review | operation_checklist | breakdown_review | covenant_signature | external_payment | payment_detail",
    )
    currency: str
    quote: EventPaymentQuoteResponse
    self_assessment_credit_opt_in: bool
    peer_verification_credit_opt_in: bool
    operation_checks: List[EventPaymentOperationCheckItem]
    agreed_term_ids: List[int]
    signature_file_key: Optional[str] = None
    external_payment_code: Optional[str] = Field(None, description="오투 외부 결제 paymentNo/paymentKey")
    external_payment_guide: Optional[str] = Field(
        None,
        description="외부 결제 단계 안내 메시지",
    )
    external_payment_todo: Optional[str] = Field(
        None,
        description="(하위호환) external_payment_guide와 동일한 안내 메시지",
    )
    completed_at: Optional[datetime] = None
    event_summary: EventPaymentEventSummary
    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class EventPaymentCreateResponse(BaseModel):
    payment: EventPaymentResponse
    next_action: str = Field(..., description="생성 후 FE가 이어서 진행할 다음 단계 안내")


class EventPaymentAccessStatusResponse(BaseModel):
    event_id: int
    can_enter_payment: bool = Field(..., description="결제 페이지 진입 가능 여부")
    already_paid: bool = Field(..., description="현재 사용자가 해당 이벤트 결제를 완료했는지 여부")
    reason_code: Optional[str] = Field(
        None,
        description=(
            "진입 불가 또는 참고 사유 코드. "
            "PAYMENT_ALREADY_COMPLETED | PAYMENT_CANCELLED | PAYMENT_NOT_AVAILABLE | PAYMENT_WINDOW_EXPIRED | PAYMENT_NOT_CREATED"
        ),
    )
    message: Optional[str] = Field(None, description="FE 표시 또는 로깅용 안내 메시지")
    payment_id: Optional[int] = Field(None, description="생성된 결제 ID")
    payment_status: Optional[str] = Field(None, description="DRAFT | PAYMENT_CREATED | COMPLETED | FAILED | CANCELLED")
    current_step: Optional[str] = Field(None, description="기존 결제의 현재 단계")
    event_status: Optional[str] = Field(None, description="이벤트 status")
    lifecycle_status: Optional[str] = Field(None, description="이벤트 lifecycle_status")


class MyPaymentListItemResponse(BaseModel):
    payment_id: int
    event_id: int
    event_participant_id: Optional[int] = None
    event_title: str
    space_name: str
    activity_date: str
    time_label: Optional[str] = None
    status: str = Field(..., description="DRAFT | PAYMENT_CREATED | COMPLETED | FAILED | CANCELLED")
    final_amount: float
    currency: str
    payment_date: Optional[datetime] = None
    created_at: datetime
    updated_at: Optional[datetime] = None


class MyPaymentListResponse(BaseModel):
    items: List[MyPaymentListItemResponse] = Field(default_factory=list)
    total_count: int = 0
    limit: int = 20
    offset: int = 0


class ExternalPaymentEventItemResponse(BaseModel):
    eventNo: Optional[str] = None
    type: Optional[str] = None
    amount: Optional[float] = None
    paymentKey: Optional[str] = None
    cancelReason: Optional[str] = None
    createdAt: Optional[str] = None


class ExternalPaymentDetailResponse(BaseModel):
    paymentNo: Optional[str] = None
    userId: Optional[str] = None
    orderId: Optional[str] = None
    paymentKey: Optional[str] = None
    amount: Optional[float] = None
    balanceAmount: Optional[float] = None
    status: Optional[str] = None
    method: Optional[str] = None
    approvedAt: Optional[str] = None
    createdAt: Optional[str] = None
    events: List[ExternalPaymentEventItemResponse] = Field(default_factory=list)


class ExternalPaymentLookupResponse(BaseModel):
    order_id: str
    external_status_code: int
    external_payment: Optional[ExternalPaymentDetailResponse] = None
    raw_response: Optional[Dict[str, Any]] = None


class EventPaymentCancelPreviewResponse(BaseModel):
    payment_id: int
    event_id: int
    event_title: str
    space_name: str
    activity_date: str
    time_label: Optional[str] = None
    payment_amount: float
    cancel_fee_amount: float
    refund_amount: float
    currency: str = "KRW"
    refund_policy_code: str = Field(
        ...,
        description="환불 정책 코드. BEFORE_DEADLINE_FULL_REFUND=시작 24시간 전까지 전액 환불, LATE_OR_STARTED_NO_REFUND=임박/시작 후 환불 불가",
    )
    refund_policy_label: str = Field(..., description="화면 표시용 환불 정책 라벨")
    refund_policy_summary: str = Field(..., description="취소/환불 정책 안내 문구")
    event_start_at: Optional[datetime] = Field(None, description="서버가 계산한 이벤트 시작 시각")
    trust_score_delta: int = -5
    harmony_temp_delta: float = -0.5
    reason_options: List[str] = Field(default_factory=lambda: ["일정 변경", "참여 불가", "기타"])


class EventPaymentCancelRequest(BaseModel):
    cancel_reason: str = Field(..., description="취소 사유")
    cancel_amount: Optional[float] = Field(
        None,
        ge=0,
        description="레거시 입력값. 실제 환불 금액은 서버가 시작 24시간 전 정책으로 재계산하며 이 값을 신뢰하지 않습니다.",
    )
    idempotency_key: Optional[str] = Field(None, description="멱등성 키(UUID v4). 미입력 시 서버에서 자동 생성")


class EventPaymentCancelResponse(BaseModel):
    payment_id: int
    order_id: str
    status: str
    cancel_amount: float
    balance_amount: Optional[float] = None
    canceled_at: Optional[str] = None
    external_status_code: int
    external_response: Dict[str, Any] = Field(default_factory=dict)
