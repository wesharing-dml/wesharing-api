"""이벤트 제안 요청/응답 스키마. 정책 리스크 필드와 FE 화면 입력값을 함께 받는다."""
from datetime import datetime
from typing import Optional, List, Dict, Any, Literal
from app.schemas.booking_contact import BookingContact
from pydantic import BaseModel, Field, field_validator, model_validator
from app.schemas.operating_history import OperatingCaseRequest

ParticipationMode = Literal["커뮤니티 내부", "초대 기반", "공개모집", "외부 방문자 있음"]
EquipmentType = str
NoiseLevel = Literal["조용함", "일반 대화", "음악", "라이브 공연"]
FoodPolicy = Literal["없음", "간단한 다과", "음식 조리"]
AlcoholPolicy = Literal["없음", "제한적 음주", "있음"]
ReservationType = Literal["MEETING", "SPACE_ONLY"]
EventStatus = Literal[
    "risk_pending",
    "risk_completed",
    "light_deliberation_required",
    "need_deliberation",
    "deliberation_requested",
    "rejected",
    "cancelled",
]
ProposalCheckStatus = Literal["AUTO_PASS", "LIGHT_DELIBERATION", "GENERAL_DELIBERATION", "UNKNOWN"]
EventLifecycleStatus = Literal[
    "PROPOSED",
    "UNDER_REVIEW",
    "LIGHT_DELIBERATION_REQUIRED",
    "GENERAL_DELIBERATION_REQUIRED",
    "DELIBERATION_IN_PROGRESS",
    "APPROVED",
    "PAYMENT_PENDING",
    "PAYMENT_IN_PROGRESS",
    "PAYMENT_COMPLETED",
    "EXPIRED_UNPAID",
    "EVENT_IN_PROGRESS",
    "EVENT_COMPLETED",
    "CANCELLED",
    "REJECTED",
    "FAILED",
]
PostEventAction = Literal["SUBMIT_EVIDENCE", "WRITE_REVIEW", "VIEW_RECEIPT", "NONE"]
EventNextStep = Literal[
    "PAYMENT",
    "LIGHT_REVIEW",
    "GENERAL_DELIBERATION",
    "DELIBERATION_IN_PROGRESS",
    "EVENT_RUNTIME_HOST",
    "EVENT_RUNTIME_PARTICIPANT",
    "POST_EVENT",
    "NONE",
]
IssueStatus = Literal["NEW", "IN_PROGRESS", "RESOLVED", "UNRESOLVABLE"]
IssueResolutionResult = Literal["FULLY_RESOLVED", "PARTIALLY_RESOLVED", "UNRESOLVABLE"]
IssueCategoryCode = Literal["NOISE", "TEMPERATURE", "WIFI", "SEAT", "FOOD", "ETC"]


def normalize_event_issue_category(value: Any, *, title: Any = None, description: Any = None) -> str:
    def compact_text(raw: Any) -> str:
        return str(raw or "").strip().lower().replace(" ", "").replace("_", "").replace("-", "")

    raw = str(value or "").strip()
    upper = raw.upper()
    if upper in {"NOISE", "TEMPERATURE", "WIFI", "SEAT", "FOOD", "ETC"}:
        if upper != "ETC":
            return upper
    text = compact_text(raw)
    combined = compact_text(f"{raw} {title or ''} {description or ''}")

    aliases = {
        "NOISE": ("noise", "noisy", "소음", "시끄", "소리", "음향"),
        "TEMPERATURE": ("temperature", "temp", "cold", "hot", "heating", "cooling", "온도", "추워", "춥", "더워", "덥", "난방", "냉방", "에어컨"),
        "WIFI": ("wifi", "wi-fi", "internet", "network", "와이파이", "인터넷", "네트워크"),
        "SEAT": ("seat", "chair", "seating", "좌석", "자리", "의자"),
        "FOOD": ("food", "drink", "beverage", "식음료", "음식", "음료", "간식", "위생"),
        "ETC": ("etc", "other", "기타"),
    }
    for code, keywords in aliases.items():
        if code == "ETC":
            continue
        if any(keyword in text for keyword in keywords):
            return code
    for code, keywords in aliases.items():
        if code == "ETC":
            continue
        if any(keyword in combined for keyword in keywords):
            return code
    if any(keyword in text or keyword in combined for keyword in aliases["ETC"]):
        return "ETC"
    return "ETC"


class EventProposalRequest(BaseModel):
    """이벤트 제안 요청. 정책 리스크 필드와 화면 입력값을 함께 저장한다."""

    activity_date: str = Field(..., description="활동 시작일 (YYYY-MM-DD)")
    activity_end_date: Optional[str] = Field(None, description="활동 종료일 (YYYY-MM-DD). 단일 일자 이벤트는 null 가능")
    time_slots: Optional[List[str]] = Field(None, description="시간대 목록. 예: [\"10:00~12:00\"]")
    start_time: Optional[str] = Field(None, description="시작 시각 (HH:MM)")
    end_time: Optional[str] = Field(None, description="종료 시각 (HH:MM)")
    activity_start_at: Optional[datetime] = Field(None, description="이벤트 시작 시각 ISO 8601. offset/Z가 있으면 그대로 UTC 변환, offset이 없으면 KST로 해석")
    activity_end_at: Optional[datetime] = Field(None, description="이벤트 종료 시각 ISO 8601. offset/Z가 있으면 그대로 UTC 변환, offset이 없으면 KST로 해석")
    title: Optional[str] = Field(None, description="활동 제목. SPACE_ONLY는 서버가 자동 생성")
    expected_participants: int = Field(..., ge=1, description="예상 참여 인원")
    purpose: Optional[str] = Field(None, description="활동 설명/목적")
    categories: Optional[List[str]] = Field(None, description="활동 유형 목록. 예: [\"공연\", \"마켓\"]")
    participation_mode: Optional[ParticipationMode] = Field(None, description="참여 방식")
    equipment_types: Optional[List[EquipmentType]] = Field(
        None,
        description="사용 장비 목록. 기타/직접입력 항목을 포함할 수 있으므로 한글 원문 배열로 보낸다.",
        examples=[["마이크,스피커", "작은 테이블, 의자"]],
    )
    noise_level: Optional[NoiseLevel] = Field(None, description="소음 수준")
    food_policy: Optional[FoodPolicy] = Field(None, description="전송값: 없음 / 간단한 다과 / 음식 조리. 신규 화면의 간단한 다과 표시는 간단한 다과·식사. 음식 조리는 최소 간단조정으로 제공자 확인 필요")
    alcohol_policy: Optional[AlcoholPolicy] = Field(None, description="음주 여부")
    special_requests: Optional[str] = Field(None, description="행사 목적 및 특별 요청 (선택)")
    space_id: int = Field(..., description="선택한 공간 ID (내부 DB spaces.id)")
    reservation_type: ReservationType = Field("MEETING", description="MEETING | SPACE_ONLY")
    purpose_detail: Optional[str] = Field(None, description="SPACE_ONLY에서 categories에 OTHER가 포함될 때 필수")
    equipment_detail: Optional[str] = Field(None, description="SPACE_ONLY에서 장비 사용/반입 선택 시 필수")

    @model_validator(mode="after")
    def validate_reservation_fields(self):
        if self.reservation_type == "MEETING" and not str(self.title or "").strip():
            raise ValueError("title is required for MEETING")
        if self.reservation_type == "SPACE_ONLY":
            if not self.purpose or not str(self.purpose).strip():
                raise ValueError("purpose is required for SPACE_ONLY")
            categories = {str(item).upper() for item in (self.categories or [])}
            if "OTHER" in categories and not str(self.purpose_detail or "").strip():
                raise ValueError("purpose_detail is required when SPACE_ONLY category is OTHER")
            equipment = [str(item).strip().upper() for item in (self.equipment_types or [])]
            # 앱의 "없음" 선택값은 장비 미사용을 뜻한다. 세부 입력을 강제하면 안 된다.
            requires_detail = any(
                item not in {"", "NONE", "NO_USE", "NO EQUIPMENT", "사용 안 함", "사용안함", "미사용", "없음"}
                for item in equipment
            )
            if requires_detail and not str(self.equipment_detail or "").strip():
                raise ValueError("equipment_detail is required when equipment is used or brought in")
        return self


class EventProposalPatchRequest(BaseModel):
    resubmit_with_current_rules: bool = Field(False, description="현재 규칙을 확인하고 명시적으로 재제출할 때만 true. 이전 신청 규칙 사본·승인 조건은 이력으로 보존. 제목·소개만 수정하면 false 유지")
    space_id: Optional[int] = Field(None, description="변경할 공간 ID (내부 DB spaces.id)")
    activity_date: Optional[str] = Field(None, description="활동 시작일 (YYYY-MM-DD)")
    activity_end_date: Optional[str] = Field(None, description="활동 종료일 (YYYY-MM-DD)")
    time_slots: Optional[List[str]] = Field(None, description="시간대 목록. 예: [\"10:00~12:00\"]")
    start_time: Optional[str] = Field(None, description="시작 시각 (HH:MM)")
    end_time: Optional[str] = Field(None, description="종료 시각 (HH:MM)")
    activity_start_at: Optional[datetime] = Field(None, description="이벤트 시작 시각 ISO 8601. offset/Z가 있으면 그대로 UTC 변환, offset이 없으면 KST로 해석")
    activity_end_at: Optional[datetime] = Field(None, description="이벤트 종료 시각 ISO 8601. offset/Z가 있으면 그대로 UTC 변환, offset이 없으면 KST로 해석")
    title: Optional[str] = Field(None, description="활동 제목")
    expected_participants: Optional[int] = Field(None, ge=1, description="예상 참여 인원")
    purpose: Optional[str] = Field(None, description="활동 설명/목적")
    categories: Optional[List[str]] = Field(None, description="카테고리 목록")
    participation_mode: Optional[ParticipationMode] = Field(None, description="참여 방식")
    equipment_types: Optional[List[EquipmentType]] = Field(
        None,
        description="사용 장비 목록. 기타/직접입력 항목을 포함할 수 있으므로 한글 원문 배열로 보낸다.",
        examples=[["마이크,스피커", "작은 테이블, 의자"]],
    )
    noise_level: Optional[NoiseLevel] = Field(None, description="소음 수준")
    food_policy: Optional[FoodPolicy] = Field(None, description="전송값: 없음 / 간단한 다과 / 음식 조리. 신규 화면의 간단한 다과 표시는 간단한 다과·식사. 음식 조리는 최소 간단조정으로 제공자 확인 필요")
    alcohol_policy: Optional[AlcoholPolicy] = Field(None, description="음주 여부")
    special_requests: Optional[str] = Field(None, description="행사 목적 및 특별 요청")


class SpaceOnlyReservationRequest(EventProposalRequest):
    reservation_type: Literal["SPACE_ONLY"] = "SPACE_ONLY"
    title: Optional[str] = None


class EventConfirmedCondition(BaseModel):
    """함께조정으로 확정된 이벤트별 예외/제한 조건."""

    field_key: str
    label: str
    original_value: Optional[str] = None
    adjusted_value: str
    applied_to_event: bool = False


class EarlyEventEndResponse(BaseModel):
    event_id: int
    lifecycle_status: Literal["EVENT_COMPLETED"] = "EVENT_COMPLETED"
    early_ended_at: datetime | None = Field(None, description="수동 종료 시각 UTC")
    already_ended: bool


class EventProposalResponse(BaseModel):
    """이벤트 제안 저장 후 응답. risk_assess_result, status(decision 기반) 포함."""

    id: int
    payment_id: Optional[int] = Field(None, description="현재 사용자 기준 결제 ID (events/me에서 매핑)")
    my_application_status: Literal["APPLIED", "APPROVED", "REJECTED", "CANCELLED"] | None = None
    reservation_contact: BookingContact | None = Field(None, description="예약 당시 연락처. 해당 공간 제공자만 조회 가능")
    early_ended_at: datetime | None = Field(None, description="수동 종료 시각 UTC")
    space_id: int
    proposer_id: int
    activity_date: str
    activity_end_date: Optional[str] = None
    time_slots: Optional[List[str]] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    activity_start_at: Optional[datetime] = Field(None, description="이벤트 시작 시각 UTC")
    activity_end_at: Optional[datetime] = Field(None, description="이벤트 종료 시각 UTC")
    title: str
    expected_participants: int
    purpose: Optional[str] = None
    categories: Optional[List[str]] = None
    participation_mode: Optional[str] = None
    equipment_types: Optional[List[str]] = None
    noise_level: Optional[str] = None
    food_policy: Optional[str] = None
    alcohol_policy: Optional[str] = None
    confirmed_conditions: List[EventConfirmedCondition] = Field(
        default_factory=list,
        description="함께조정 A안으로 확정된 기존 조건과 다른 세부 운영 제한",
    )
    special_requests: Optional[str] = None
    reservation_type: ReservationType = Field("MEETING", description="MEETING | SPACE_ONLY")
    status: EventStatus = Field(
        ...,
        description=(
            "이벤트 정책 상태(enum). "
            "risk_pending=리스크 계산/검토 대기, "
            "risk_completed=자동 허가(문제 없음), "
            "light_deliberation_required=경량 숙의 필요, "
            "need_deliberation=일반 숙의 필요, "
            "deliberation_requested=숙의 제안서 제출 완료(검토 진행)"
        ),
        examples=["risk_completed"],
    )
    lifecycle_status: EventLifecycleStatus = Field(
        ...,
        description=(
            "이벤트 전체 라이프사이클 상태(enum, 정책+숙의+결제+운영 통합). "
            "PROPOSED=제안 생성, UNDER_REVIEW=정책 검토중, "
            "LIGHT_DELIBERATION_REQUIRED=경량 숙의 필요, GENERAL_DELIBERATION_REQUIRED=일반 숙의 필요, "
            "DELIBERATION_IN_PROGRESS=숙의 진행중, APPROVED=승인 완료, "
            "PAYMENT_PENDING=결제 대기, PAYMENT_IN_PROGRESS=결제 진행중, PAYMENT_COMPLETED=결제 완료, "
            "EXPIRED_UNPAID=결제 미완료 상태로 운영 종료시각 경과, "
            "EVENT_IN_PROGRESS=이벤트 운영/이용 진행중(운영 시간 시작 후), "
            "EVENT_COMPLETED=이벤트 운영 종료/완료(운영 시간 종료 후), "
            "CANCELLED=취소, FAILED=실패"
        ),
        examples=["PAYMENT_PENDING"],
    )
    risk_assess_result: Optional[Dict[str, Any]] = Field(None, description="내부 리스크 스코어 계산 결과(JSON)")
    proposal_check_status: Optional[ProposalCheckStatus] = Field(
        None,
        description="정책 체크 판정: AUTO_PASS | LIGHT_DELIBERATION | GENERAL_DELIBERATION",
    )
    mismatch_count: int = Field(0, description="정책 체크에서 PASS가 아닌 항목 개수")
    proposal_check_result: Optional[Dict[str, Any]] = Field(
        None,
        description="정책 체크 상세 결과(items, review_result 포함). FE에서 항목별 PASS/WARN/FAIL 렌더링에 사용",
    )
    effective_event_status: EventStatus = Field(
        ...,
        description=(
            "FE 라우팅 기준이 되는 최종 이벤트 정책 상태. "
            "proposal_check_status=AUTO_PASS이면 Low/Medium Risk까지는 risk_completed로 결제 진입 가능하며, "
            "risk_assess_result.risk_class가 High일 때만 need_deliberation으로 상향될 수 있습니다. "
            "경량 숙의 조정안 제출 후 공간 등록자 검토 대기 상태는 원본 status가 light_deliberation_required여도 "
            "effective_event_status=deliberation_requested, lifecycle_status=DELIBERATION_IN_PROGRESS, "
            "next_step=DELIBERATION_IN_PROGRESS로 내려갑니다. "
            "FE는 자동/경량/일반 분기를 proposal_check_status가 아니라 이 필드 또는 status 기준으로 처리해야 합니다."
        ),
        examples=["deliberation_requested"],
    )
    next_step: EventNextStep = Field(
        "NONE",
        description=(
            "현재 이벤트의 다음 화면/행동 힌트. "
            "PAYMENT=결제 진입, LIGHT_REVIEW=경량 숙의 조정/검토, "
            "GENERAL_DELIBERATION=일반 숙의 피어그룹 선택/요청, "
            "DELIBERATION_IN_PROGRESS=경량 조정안 제출 후 검토 대기 또는 일반 숙의 진행중, "
            "EVENT_RUNTIME_HOST=진행중 이벤트 운영자 체크인/라이브 대시보드, "
            "EVENT_RUNTIME_PARTICIPANT=진행중 이벤트 참여자 체크인/이용 현황, "
            "POST_EVENT=종료 후 증빙/리뷰, NONE=없음"
        ),
        examples=["LIGHT_REVIEW"],
    )
    next_step_endpoint: Optional[str] = Field(
        None,
        description="next_step 수행 또는 진입에 사용할 권장 API 경로. PAYMENT일 때 기존 결제가 있으면 GET, 없으면 POST로 사용합니다.",
    )
    next_step_method: Optional[Literal["GET", "POST", "PATCH"]] = Field(
        None,
        description="next_step_endpoint 호출 메서드. PAYMENT는 결제 레코드 존재 여부에 따라 GET 또는 POST가 내려옵니다.",
    )
    post_event_action: PostEventAction = Field(
        "NONE",
        description=(
            "완료 이벤트 카드에서 현재 사용자가 수행해야 할 다음 액션. "
            "SUBMIT_EVIDENCE=증빙 제출 화면으로 이동, WRITE_REVIEW=리뷰 작성 화면으로 이동, "
            "VIEW_RECEIPT=영수증/Trust receipt 조회, NONE=추가 액션 없음. "
            "FE는 EVENT_COMPLETED를 영수증 보기로 고정하지 말고 이 값을 우선 사용해야 합니다."
        ),
        examples=["WRITE_REVIEW"],
    )
    post_event_action_label: Optional[str] = Field(
        None,
        description="post_event_action에 맞는 버튼 문구. 예: 증빙 제출하기, 리뷰 작성하기, 영수증 보기",
    )
    post_event_action_endpoint: Optional[str] = Field(
        None,
        description="post_event_action 수행에 사용할 API 경로. 화면 이동 시 라우팅 기준으로 사용할 수 있습니다.",
    )
    post_event_action_method: Optional[Literal["GET", "POST"]] = Field(
        None,
        description="post_event_action_endpoint 호출 메서드",
    )
    review_required: bool = Field(False, description="현재 사용자가 이벤트 리뷰를 작성해야 하는지 여부")
    review_submitted: bool = Field(False, description="현재 사용자가 이벤트 리뷰를 이미 작성했는지 여부")
    evidence_submission_required: bool = Field(False, description="현재 사용자가 체크아웃/증빙을 제출해야 하는지 여부")
    evidence_submitted: bool = Field(False, description="현재 사용자의 체크아웃/증빙 제출 완료 여부")
    deep_link: Optional[str] = Field(None, description="앱 커스텀 스킴 링크. 예: wesharing://event/{event_id}")
    universal_link: Optional[str] = Field(None, description="Universal/App Link 웹 링크. 예: https://wesharing.co.kr/event/{event_id}")
    open_link: Optional[str] = Field(None, description="브라우저/카카오톡 fallback용 앱 열기 링크. 예: https://wesharing.co.kr/open/event/{event_id}")
    created_at: Optional[str] = None


class EventProposalCheckResponse(BaseModel):
    """이벤트 제안 검토 결과 전용 응답."""

    event_id: int
    status: ProposalCheckStatus = Field(
        ...,
        description=(
            "제안서 정책 판정(enum). "
            "AUTO_PASS=문제 없음, LIGHT_DELIBERATION=경량 숙의 필요, "
            "GENERAL_DELIBERATION=일반 숙의 필요, UNKNOWN=판정 불가"
        ),
        examples=["AUTO_PASS"],
    )
    effective_event_status: str = Field(
        ...,
        description=(
            "최종 이벤트 진행 상태(실제 라우팅 기준). "
            "proposal_check_status와 별개로 risk score class가 더 높은 경우 "
            "light_deliberation_required / need_deliberation이 될 수 있습니다. "
            "FE에서는 결제/숙의/다음단계 분기 판단 시 status 대신 이 값을 사용해야 합니다."
        ),
        examples=["risk_completed"],
    )
    mismatch_count: int = Field(..., description="정책 체크 불일치 개수")
    proposal_check_result: Dict[str, Any] = Field(..., description="항목별 판정 결과")


class EventRiskAnalysisResultResponse(BaseModel):
    event_id: int
    event_title: str
    space_name: str
    effective_event_status: EventStatus = Field(
        ...,
        description="최종 이벤트 진행 상태. 리스크 분석 결과 화면 이후 라우팅은 이 값을 기준으로 처리한다.",
    )
    next_step: EventNextStep = Field(
        ...,
        description=(
            "리스크 분석 결과 화면 이후 다음 행동 힌트. "
            "PAYMENT=결제, LIGHT_REVIEW=경량 숙의, GENERAL_DELIBERATION=일반 숙의, "
            "DELIBERATION_IN_PROGRESS=일반 숙의 진행중, "
            "EVENT_RUNTIME_HOST=진행중 이벤트 운영자 체크인/라이브 대시보드, "
            "EVENT_RUNTIME_PARTICIPANT=진행중 이벤트 참여자 체크인/이용 현황, "
            "POST_EVENT=종료 후 액션"
        ),
    )
    next_step_endpoint: Optional[str] = Field(None, description="next_step 수행 또는 진입에 사용할 권장 API 경로")
    next_step_method: Optional[Literal["GET", "POST", "PATCH"]] = Field(None, description="next_step_endpoint 호출 메서드")
    schedule_label: Optional[str] = Field(None, description="화면 상단 카드에 표시할 일정 텍스트")
    thumbnail_url: Optional[str] = Field(None, description="이벤트/공간 대표 이미지 URL")
    display_score: float = Field(..., description="화면에 표시할 점수(안전 점수 0~100)")
    risk_score: Optional[float] = Field(None, description="원본 리스크 점수(0~100)")
    safety_score: Optional[float] = Field(None, description="안전 점수(100-risk_score)")
    risk_class: Optional[str] = Field(None, description="Low | Medium | High")
    peer_endorsement_status: Literal["NOT_REQUIRED", "PENDING", "COMPLETED"] = Field(
        ...,
        description="피어 보증 상태",
    )
    peer_endorsement_label: str = Field(..., description="피어 보증 상태 표시 문구")
    description: Optional[str] = Field(None, description="점수 하단 안내 문구")
    manner_summary_label: str = Field(..., description="분석 요약 카드용 매너 요약")
    penalty_count: int = Field(..., description="누적 패널티/규칙 위반 건수")
    penalty_summary_label: str = Field(..., description="패널티 요약 카드용 문구")
    self_assessment_credit_opt_in: bool = Field(False, description="Self-assessment 위험 점수에 따른 할인 선택 여부")
    peer_verification_credit_opt_in: bool = Field(False, description="Peer 보증 위험 점수에 따른 할인 선택 여부")


class EventRiskAnalysisResultPatchRequest(BaseModel):
    self_assessment_credit_opt_in: Optional[bool] = Field(
        None,
        description="Self-assessment 위험 점수에 따른 할인 선택 여부",
    )
    peer_verification_credit_opt_in: Optional[bool] = Field(
        None,
        description="Peer 보증 위험 점수에 따른 할인 선택 여부",
    )


class EventFalloutNextAction(BaseModel):
    key: str = Field(..., description="복구 행동 키")
    label: str = Field(..., description="복구 행동 라벨")
    description: Optional[str] = Field(None, description="복구 행동 상세 설명")
    suggested_endpoint: Optional[str] = Field(None, description="추천 호출 API 경로")
    suggested_method: Optional[Literal["GET", "POST", "PATCH"]] = Field(None, description="추천 호출 메서드")


class EventFalloutGuideResponse(BaseModel):
    event_id: int
    event_title: str
    lifecycle_status: EventLifecycleStatus = Field(..., description="현재 이벤트 라이프사이클 상태")
    policy_status: EventStatus = Field(..., description="현재 이벤트 정책 상태")
    is_fallout: bool = Field(..., description="현재 상태가 복구 경로(Fallout)가 필요한 상태인지 여부")
    fallout_reason: Optional[str] = Field(None, description="복구 경로 진입 사유")
    recovery_target_status: Optional[EventLifecycleStatus] = Field(None, description="복구 후 목표 상태")
    next_actions: List[EventFalloutNextAction] = Field(default_factory=list, description="사용자가 다음에 수행할 복구 행동 목록")
    updated_at: Optional[datetime] = None


class EventRuntimeQrResponse(BaseModel):
    event_id: int
    qr_token: str
    qr_scan_endpoint: str
    qr_content: str = Field(..., description="FE가 그대로 QR로 인코딩할 값(JSON 문자열)")
    qr_app_link: Optional[str] = Field(
        None, description="기본 카메라로 열 수 있는 HTTPS QR 인코딩 값. 앱은 URL fragment의 qr_token으로 체크인합니다."
    )
    expires_at: Optional[datetime] = None


class EventQrCheckInRequest(BaseModel):
    qr_token: Optional[str] = Field(None, description="운영자가 생성한 QR 토큰. JSON 또는 서버가 발급한 HTTPS qr_app_link URL 전체를 보내도 서버에서 qr_token을 추출합니다.")
    qr_content: Optional[str] = Field(None, description="QR 생성 API의 qr_content JSON 문자열 또는 qr_app_link HTTPS URL")
    token: Optional[str] = Field(None, description="호환용 QR 토큰 필드")
    checkin_source: Literal["notification", "settings", "unknown"] | None = Field(
        None,
        description="체크인 화면 진입 경로. 알림은 notification, 설정 QR 체크인은 settings. 미전달 요청은 기존 앱 호환을 위해 허용합니다.",
    )
    notification_id: Optional[int] = Field(
        None,
        gt=0,
        description="checkin_source=notification인 경우 사용자가 연 푸시 알림 ID. 진입 경로 감사 로그용입니다.",
    )


class EventQrCheckInPreviewResponse(BaseModel):
    event_id: int
    event_title: str
    space_name: str
    starts_at: datetime | None
    ends_at: datetime | None
    qr_expires_at: datetime | None
    already_checked_in: bool
    requires_confirmation: bool = Field(..., deprecated=True, description="기존 확인 화면 호환용. 새 자동 체크인 흐름에서는 requires_checkin_request를 사용합니다.")
    requires_checkin_request: bool = Field(..., description="true면 별도 최종 체크인 POST가 필요합니다. 사용자 확인 버튼을 요구하는 의미는 아닙니다.")
    checkin_available_at: datetime = Field(..., description="모임 시작 60분 전의 UTC 시각")


class EventQrCheckInStatusRequest(EventQrCheckInRequest):
    event_id: int | None = Field(None, ge=1, description="QR 토큰을 잃은 경우의 본인 참여·출석 조회용 모임 ID")


class EventQrCheckInStatusResponse(BaseModel):
    status: Literal["CHECKED_IN", "CHECKED_OUT", "NOT_CHECKED_IN", "UNKNOWN"]
    event_id: int | None = None
    attendance_id: int | None = None
    already_checked_in: bool = False
    checked_in_at: datetime | None = None
    checked_out_at: datetime | None = None


class EventQrCheckInResponse(BaseModel):
    event_id: int
    event_participant_id: int
    checked_in_at: datetime
    status: Literal["CHECKED_IN"] = Field(..., description="체크인 상태(enum). 현재 CHECKED_IN만 사용")
    participant_created: bool = Field(False, description="이 요청에서 사전 신청 없는 현장 참여자를 새로 등록했는지 여부. 재스캔이나 기존 신청자는 false.")
    already_checked_in: bool = Field(False, description="true이면 기존 체크인 완료 기록을 반환한 것으로, 출석·알림·DID 검증을 추가 실행하지 않습니다.")


class EventRuntimeStatusRuleSummary(BaseModel):
    food: Optional[str] = None
    noise: Optional[str] = None
    restricted_devices: List[str] = Field(default_factory=list)
    cleanup_items: Optional[str] = None
    provided_equipment: List[str] = Field(default_factory=list)


class EventRuntimeStatusResponse(BaseModel):
    event_id: int
    event_title: str
    space_name: str
    elapsed_seconds: int = 0
    reserved_seconds: int = 0
    checked_in_at: Optional[datetime] = None
    latest_attendance_status: Optional[Literal["CHECKED_IN", "CHECKED_OUT"]] = Field(
        None,
        description="최신 출석 로그 상태",
    )
    checkout_submission_allowed: bool = Field(
        True,
        description="체크아웃 제출 가능 여부. false면 FE에서 제출 화면 진입/버튼을 차단해야 합니다.",
    )
    checkout_block_code: Optional[str] = Field(
        None,
        description="체크아웃 제출 차단 코드 (예: EVENT_ALREADY_CHECKED_OUT, EVENT_CHECKIN_REQUIRED)",
    )
    checkout_block_content: Optional[str] = Field(
        None,
        description="체크아웃 제출 차단 안내 문구",
    )
    rules: EventRuntimeStatusRuleSummary


class EventRuntimeCheckoutChecklist(BaseModel):
    cleanup_completed: bool = Field(..., description="공간 정리 여부")
    energy_safety_completed: bool = Field(..., description="에너지 및 안전 점검 여부")
    fixtures_facilities_ok: bool = Field(..., description="비품 및 시설 이상 없음 여부")
    security_closed: bool = Field(..., description="보안 및 폐쇄 확인 여부")
    community_issue_free: bool = Field(..., description="커뮤니티/이웃 관련 특이사항 없음 여부")


class EventRuntimeCheckoutSubmitRequest(BaseModel):
    checklist: EventRuntimeCheckoutChecklist
    memo: Optional[str] = Field(None, max_length=3000, description="기타 메모")


class EventRuntimeCheckoutImageAsset(BaseModel):
    key: str = Field(..., description="체크아웃 이미지 S3 key")
    url: str = Field(..., description="체크아웃 이미지 접근 URL")
    sort: int = Field(..., description="정렬 순서")


class EventRuntimeCheckoutLocalizedText(BaseModel):
    """SLM condition-review natural-language text in both supported locales."""

    ko: str = Field(..., description="한국어 문구")
    en: str = Field(..., description="영어 문구")


class EventRuntimeCheckoutImageSuitability(BaseModel):
    status: Literal["SUITABLE", "PARTIALLY_SUITABLE", "UNSUITABLE"]
    analyzable: bool
    quality_issues: List[EventRuntimeCheckoutLocalizedText] = Field(default_factory=list)
    coverage_issues: List[EventRuntimeCheckoutLocalizedText] = Field(default_factory=list)


class EventRuntimeCheckoutConditionResult(BaseModel):
    status: Literal["NO_ISSUE", "ISSUE_DETECTED", "UNDETERMINED"]
    description: Optional[EventRuntimeCheckoutLocalizedText] = None


class EventRuntimeCheckoutImageFinding(BaseModel):
    image_index: int
    image_url: Optional[str] = None
    suitability: Literal["SUITABLE", "PARTIALLY_SUITABLE", "UNSUITABLE"]
    issues: List[EventRuntimeCheckoutLocalizedText] = Field(default_factory=list)
    findings: List[EventRuntimeCheckoutLocalizedText] = Field(default_factory=list)


class EventRuntimeCheckoutConditionReview(BaseModel):
    """AI is advisory only; the provider always records the final decision."""

    status: Literal["NOT_REQUESTED", "COMPLETED", "FAILED"]
    overall_result: Optional[Literal["GOOD", "CHECK_REQUIRED", "UNDETERMINED"]] = None
    summary: Optional[EventRuntimeCheckoutLocalizedText] = None
    image_suitability: Optional[EventRuntimeCheckoutImageSuitability] = None
    condition_results: Optional[dict[str, EventRuntimeCheckoutConditionResult]] = None
    image_findings: List[EventRuntimeCheckoutImageFinding] = Field(default_factory=list)
    provider_check_items: List[EventRuntimeCheckoutLocalizedText] = Field(default_factory=list)
    conflicting_findings: Optional[bool] = None
    error_code: Optional[str] = None
    error_message: Optional[EventRuntimeCheckoutLocalizedText] = None
    analyzed_at: Optional[datetime] = None


class EventRuntimeCheckoutResponse(BaseModel):
    event_id: int
    attendance_log_id: int
    status: Literal["CHECKED_IN", "CHECKED_OUT"] = Field(..., description="출석 로그 상태")
    checked_in_at: datetime
    checked_out_at: Optional[datetime] = None
    checklist: EventRuntimeCheckoutChecklist
    memo: Optional[str] = None
    reference_image_url: Optional[str] = Field(None, description="공간 등록 기준 이미지 URL")
    checkout_images: List[EventRuntimeCheckoutImageAsset] = Field(default_factory=list, description="체크아웃 제출 이미지 목록")
    similarity_check_status: Literal["SKIPPED", "NO_REFERENCE", "COMPLETED", "FAILED"] = Field(
        ...,
        description="하위 호환 필드. 2026-08 이후 신규 체크아웃은 기준 이미지 비교를 수행하지 않아 SKIPPED로 반환됩니다.",
    )
    average_similarity: Optional[float] = Field(None, description="평균 유사도(0.0~1.0)")
    similarities: List[float] = Field(default_factory=list, description="업로드 이미지별 유사도")
    evidence_requested: bool = Field(False, description="추가 증빙 제출 알림 발송 여부")
    condition_review: EventRuntimeCheckoutConditionReview = Field(
        ..., description="사용 후 공간 상태 AI 검토 결과. 참고용이며 자동 승인/거절에 사용되지 않습니다."
    )


class EventRuntimeRecentActivityItem(BaseModel):
    type: Literal["CHECK_IN", "ISSUE_REPORTED", "ISSUE_UPDATED"] = "CHECK_IN"
    label: str
    sub_label: Optional[str] = None
    occurred_at: datetime


class EventRuntimeHostDashboardResponse(BaseModel):
    event_id: int
    event_title: str
    live_status: Literal["LIVE", "ENDED", "UPCOMING"] = "LIVE"
    can_end_early: bool = False
    early_ended_at: datetime | None = None
    current_participants: int = 0
    recent_checkins_5m: int = 0
    total_participants: int = 0
    checked_in_total: int = 0
    participation_rate: float = 0.0
    latest_activities: List[EventRuntimeRecentActivityItem] = Field(default_factory=list)


class EventRecommendedSpaceItem(BaseModel):
    space_id: int = Field(..., description="내부 공간 ID (spaces.id)")
    name: str = Field(..., description="공간 이름")
    address: str = Field(..., description="공간 주소")
    space_type: Optional[str] = Field(None, description="공간 유형")
    max_capacity: Optional[int] = Field(None, description="최대 수용 인원")
    distance_km: Optional[float] = Field(
        None,
        description="현재 위치 좌표를 전달한 경우 해당 좌표와의 거리(km). 좌표 미전달 시 null",
    )
    recommendation_reason: Literal["DISTRICT_MATCH", "REGION_5KM", "RANDOM_FILL"] = Field(
        ...,
        description="추천 사유. DISTRICT_MATCH=요청 시군구 일치. REGION_5KM/RANDOM_FILL은 과거 응답 호환용 값이며 신규 응답에서는 반환하지 않음",
    )


class EventRecommendedSpaceListResponse(BaseModel):
    region: Optional[str] = Field(None, description="회원가입/프로필에 저장된 사용자 지역")
    district: Optional[str] = Field(None, description="추천에 적용한 시·군·구. 해석 또는 매칭 실패 시 null")
    radius_km: float = Field(0.0, description="하위 호환 필드. 시군구 일치 추천에서는 항상 0")
    items: List[EventRecommendedSpaceItem] = Field(default_factory=list, description="추천 공간 목록(최대 5개)")


class EventSearchItem(BaseModel):
    event_id: int = Field(..., description="이벤트 ID")
    title: str = Field(..., description="이벤트 제목")
    purpose: Optional[str] = Field(None, description="이벤트 설명/목적")
    categories: List[str] = Field(default_factory=list, description="이벤트 활동 유형 목록. 예: 공연, 워크숍, 파티, 토론, 마켓, 회의, 축제, 독서모임")
    expected_participants: Optional[int] = Field(None, description="예상 참여 인원")
    participation_mode: Optional[str] = Field(None, description="참여 방식")
    fee_type: Optional[str] = Field(None, description="참가 조건 필터용 값. 현재 결제 예상금액 기준 free/paid로 산출")
    distance_km: Optional[float] = Field(None, description="latitude/longitude 전달 시 현재 위치 기준 거리(km)")
    space_id: int = Field(..., description="공간 ID")
    space_name: Optional[str] = Field(None, description="공간 이름")
    space_address: Optional[str] = Field(None, description="공간 주소")
    space_coordinate: Optional[dict[str, Any]] = Field(None, description="지도 표시용 공간 좌표. {'lat': float, 'lng': float}")
    activity_date: str = Field(..., description="이벤트 시작일 (YYYY-MM-DD)")
    activity_end_date: Optional[str] = Field(None, description="이벤트 종료일 (YYYY-MM-DD)")
    start_time: Optional[str] = Field(None, description="이벤트 시작시각 (HH:MM)")
    end_time: Optional[str] = Field(None, description="이벤트 종료시각 (HH:MM)")
    activity_start_at: Optional[datetime] = Field(None, description="이벤트 시작 시각 UTC")
    activity_end_at: Optional[datetime] = Field(None, description="이벤트 종료 시각 UTC")
    status: EventStatus = Field(..., description="이벤트 정책 상태")
    lifecycle_status: EventLifecycleStatus = Field(..., description="이벤트 라이프사이클 상태")
    thumbnail_url: Optional[str] = Field(None, description="이벤트 대표 이미지 URL(공간 첫 이미지)")
    created_at: Optional[datetime] = Field(None, description="이벤트 생성 시각")
    deep_link: Optional[str] = Field(None, description="앱 커스텀 스킴 링크. 예: wesharing://event/{event_id}")
    universal_link: Optional[str] = Field(None, description="Universal/App Link 웹 링크. 예: https://wesharing.co.kr/event/{event_id}")
    open_link: Optional[str] = Field(None, description="브라우저/카카오톡 fallback용 앱 열기 링크. 예: https://wesharing.co.kr/open/event/{event_id}")


class EventSearchListResponse(BaseModel):
    query: str = Field("", description="검색어. 빈 문자열이면 기본 이벤트 목록")
    items: List[EventSearchItem] = Field(default_factory=list, description="이벤트 검색 결과 목록")
    total_count: int = Field(0, description="검색 결과 총 건수")
    limit: int = Field(..., description="요청 limit")
    offset: int = Field(..., description="요청 offset")


class EventParticipationRuleItem(BaseModel):
    term_id: int
    title: str
    content: str
    is_required: bool = True
    sort_order: int = 0


class EventProposerSummary(BaseModel):
    user_id: int = Field(..., description="이벤트 등록자 user id")
    nickname: Optional[str] = Field(None, description="이벤트 등록자 닉네임")
    profile_image: Optional[str] = Field(None, description="이벤트 등록자 프로필 이미지")
    score: Optional[float] = Field(None, description="이벤트 등록자 신뢰 점수")
    level: Optional[int] = Field(None, description="이벤트 등록자 레벨")
    introduce: Optional[str] = Field(None, description="이벤트 등록자 소개")


class EventParticipationViewResponse(BaseModel):
    event_id: int
    proposer: Optional[EventProposerSummary] = Field(None, description="이벤트 등록자 요약 정보")
    title: str
    activity_date: str
    activity_end_date: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    activity_start_at: Optional[datetime] = Field(None, description="이벤트 시작 시각 UTC")
    activity_end_at: Optional[datetime] = Field(None, description="이벤트 종료 시각 UTC")
    duration_hours: Optional[float] = Field(None, description="시작/종료 시각 기반 계산값")
    space_id: int
    space_name: str
    space_address: Optional[str] = None
    thumbnail_url: Optional[str] = None
    current_participants: int = 0
    max_participants: int = 0
    remaining_slots: int = Field(0, ge=0, description="확정된 모집 정원에서 현재 참여 인원을 뺀 잔여 자리 수")
    applicant_name: Optional[str] = None
    applicant_contact: Optional[str] = Field(
        None,
        description="신청자 연락처. 기존 신청이 있으면 신청 시점 snapshot 값이 내려갑니다.",
    )
    applicant_email: Optional[str] = None
    default_participant_count: int = 1
    min_participant_count: int = 1
    max_participant_count: int = 1
    participant_message_max_length: int = 500
    participation_rules: List[EventParticipationRuleItem] = Field(default_factory=list)
    event_policy_agreement_label: str = "이벤트 참여 규칙 및 취소 정책에 동의합니다."
    deep_link: Optional[str] = Field(None, description="앱 커스텀 스킴 링크. 예: wesharing://event/{event_id}")
    universal_link: Optional[str] = Field(None, description="Universal/App Link 웹 링크. 예: https://wesharing.co.kr/event/{event_id}")
    open_link: Optional[str] = Field(None, description="브라우저/카카오톡 fallback용 앱 열기 링크. 예: https://wesharing.co.kr/open/event/{event_id}")


class EventParticipantApplicantResponse(BaseModel):
    participant_id: int = Field(..., description="이벤트 참여 신청 ID")
    user_id: int = Field(..., description="참여 신청자 user id")
    nickname: Optional[str] = Field(None, description="참여 신청자 닉네임")
    applicant_contact: Optional[str] = Field(None, description="참여 신청 시점 연락처 snapshot")
    applicant_email: Optional[str] = Field(None, description="참여 신청자 이메일")
    participant_count: int = Field(1, description="신청 참여 인원")
    participant_message: Optional[str] = Field(None, description="참여 신청 시 작성한 주최자 전달 메시지")
    application_status: str = Field(..., description="APPLIED | APPROVED | REJECTED | CANCELLED")
    applied_at: Optional[datetime] = Field(None, description="신청 생성 시각")
    updated_at: Optional[datetime] = Field(None, description="신청 수정 시각")


class EventParticipantListResponse(BaseModel):
    event_id: int = Field(..., description="이벤트 ID")
    total_count: int = Field(..., description="응답에 포함된 신청 row 수")
    total_participant_count: int = Field(..., description="participant_count 합계")
    participants: List[EventParticipantApplicantResponse] = Field(default_factory=list)


class EventParticipationApplyRequest(BaseModel):
    participant_count: Optional[int] = Field(
        1,
        ge=1,
        le=2,
        description="참여 인원. Figma EVT-JOIN-02 기준 1명 또는 2명 선택 가능. 잔여 인원보다 크면 신청이 거절됩니다.",
    )
    participant_message: Optional[str] = Field(
        None,
        max_length=500,
        description="주최자 전달 메시지(선택)",
    )
    applicant_contact: Optional[str] = Field(
        None,
        max_length=50,
        description="이전 앱 호환 필드. 새 신청에는 저장된 회원 연락처를 사용합니다.",
        deprecated=True,
        examples=["010-1234-5678"],
    )
    agreed_rule_term_ids: Optional[List[int]] = Field(
        default_factory=list,
        description="참여 관련 수칙 term_id 목록(선택)",
    )
    agreed_event_policy: bool = Field(
        ...,
        description="이벤트 참여 규칙/취소 정책 동의 여부. true여야 신청 가능합니다.",
    )

    @model_validator(mode="before")
    @classmethod
    def normalize_contact_aliases(cls, data: Any):
        if isinstance(data, dict) and data.get("applicant_contact") in (None, ""):
            for alias in ("contact", "phone", "contact_phone", "applicant_phone"):
                value = data.get(alias)
                if value not in (None, ""):
                    data = dict(data)
                    data["applicant_contact"] = value
                    break
        return data

    @field_validator("applicant_contact")
    @classmethod
    def strip_applicant_contact(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class EventCancelRequest(BaseModel):
    cancel_reason: Optional[str] = Field(None, max_length=120, description="이벤트 취소 사유 선택값")
    cancel_comment: Optional[str] = Field(None, max_length=1000, description="이벤트 취소 상세 사유")


class EventCancelResponse(BaseModel):
    event_id: int
    lifecycle_status: EventLifecycleStatus
    cancelled_participant_count: int = Field(0, description="취소 상태로 전환된 참여 신청 수")
    cancelled_at: datetime


class EventParticipationCancelRequest(BaseModel):
    cancel_reason: Optional[str] = Field(None, max_length=120, description="참여 취소 사유 선택값")
    cancel_comment: Optional[str] = Field(None, max_length=1000, description="참여 취소 상세 사유")


class EventParticipationCancelResponse(BaseModel):
    event_id: int
    participant_id: int
    application_status: str = Field("CANCELLED", description="참여 신청 상태")
    payment_id: Optional[int] = Field(None, description="참여/이벤트와 연결된 결제 ID")
    payment_status: Optional[str] = Field(None, description="연결 결제 상태")
    payment_cancel_required: bool = Field(False, description="결제 취소/환불 API 호출 필요 여부")
    payment_cancel_endpoint: Optional[str] = Field(None, description="결제 취소/환불 예상 및 요청에 사용할 payment endpoint")
    cancelled_at: datetime


class EventSettlementEventSummary(BaseModel):
    event_id: int = Field(..., description="이벤트 ID")
    title: str = Field(..., description="이벤트 제목")
    activity_date: str = Field(..., description="이벤트 시작일 YYYY-MM-DD")
    activity_end_date: Optional[str] = Field(None, description="이벤트 종료일 YYYY-MM-DD")
    activity_start_at: Optional[datetime] = Field(None, description="이벤트 시작 시각 UTC")
    activity_end_at: Optional[datetime] = Field(None, description="이벤트 종료 시각 UTC")
    time_label: Optional[str] = Field(None, description="화면 표시용 이용 시간 라벨")
    duration_hours: Optional[float] = Field(None, description="정산 참고용 이용 시간")
    expected_participants: int = Field(..., description="예상/신청 인원")
    space_id: int = Field(..., description="공간 ID")
    space_name: str = Field(..., description="공간명")
    space_address: Optional[str] = Field(None, description="공간 주소")
    thumbnail_url: Optional[str] = Field(None, description="공간 대표 이미지 URL")


class EventSettlementUserSummary(BaseModel):
    user_id: int = Field(..., description="이벤트 제안자 user id")
    nickname: Optional[str] = Field(None, description="이벤트 제안자 닉네임")
    profile_image: Optional[str] = Field(None, description="이벤트 제안자 프로필 이미지")
    level: Optional[int] = Field(None, description="이벤트 제안자 레벨")
    level_label: Optional[str] = Field(None, description="화면 표시용 레벨 라벨")
    completed_usage_count: int = Field(0, description="완료 결제 기준 누적 이용 횟수")


class EventSettlementBreakdown(BaseModel):
    base_usage_fee: float = Field(..., description="기본 이용료")
    level_discount_rate: float = Field(..., description="레벨 할인율(%)")
    level_discount_rate_ratio: Optional[float] = Field(None, description="레벨 할인율 비율값. 2%는 0.02")
    level_discount_rate_label: Optional[str] = Field(None, description="화면 표시용 레벨 할인율. 예: 2%")
    level_discount_amount: float = Field(..., description="레벨 할인 금액. 화면에서는 음수 할인값으로 표시 가능")
    risk_surcharge_amount: float = Field(..., description="리스크 추가요금")
    community_operation_fee_amount: float = Field(..., description="커뮤니티 운영비")
    expected_credit_amount: float = Field(..., description="위험 점수에 따른 할인 적용 금액. 기존 예방 크레딧 필드명을 하위 호환으로 유지합니다.")
    deposit_amount: float = Field(..., description="보증금")
    settlement_amount: float = Field(..., description="예상 정산 금액")
    currency: str = Field("KRW", description="통화 코드")


class EventSettlementDetailResponse(BaseModel):
    event_id: int = Field(..., description="이벤트 ID")
    payment_id: int = Field(..., description="정산 기준 결제 ID")
    settlement_status: str = Field(
        ...,
        description=(
            "정산 상태 힌트. PAYMENT_PENDING=결제 전, PAYMENT_COMPLETED=결제 완료/정산 예정, "
            "EVENT_COMPLETED=이벤트 종료 후 정산 예정, CANCELLED=취소됨"
        ),
    )
    estimated_settlement_amount: float = Field(..., description="화면 상단 예상 정산 금액")
    usage_fee: float = Field(..., description="화면 상단 이용료")
    level_discount_amount: float = Field(..., description="화면 상단 레벨 할인 금액")
    settlement_scheduled_date: Optional[str] = Field(None, description="정산 예정일 YYYY-MM-DD. 이벤트 종료일 기준 +2일")
    settlement_scheduled_label: Optional[str] = Field(None, description="화면 표시용 정산 예정일 라벨")
    event: EventSettlementEventSummary = Field(..., description="이벤트/공간 요약")
    user: EventSettlementUserSummary = Field(..., description="이용자 요약")
    breakdown: EventSettlementBreakdown = Field(..., description="정산 내역")


class EventReviewSummaryEventInfo(BaseModel):
    event_id: int = Field(..., description="이벤트 ID")
    title: str = Field(..., description="이벤트 제목")
    purpose: Optional[str] = Field(None, description="이벤트 설명/목적")
    activity_date: str = Field(..., description="이벤트 시작일 YYYY-MM-DD")
    activity_end_date: Optional[str] = Field(None, description="이벤트 종료일 YYYY-MM-DD")
    start_time: Optional[str] = Field(None, description="이벤트 시작 시각 HH:MM")
    end_time: Optional[str] = Field(None, description="이벤트 종료 시각 HH:MM")
    activity_start_at: Optional[datetime] = Field(None, description="이벤트 시작 시각 UTC")
    activity_end_at: Optional[datetime] = Field(None, description="이벤트 종료 시각 UTC")
    schedule_label: Optional[str] = Field(None, description="화면 표시용 일정 라벨")
    duration_hours: Optional[float] = Field(None, description="시작/종료 시각 기준 이용 시간")
    space_id: int = Field(..., description="공간 ID")
    space_name: Optional[str] = Field(None, description="공간명")
    space_address: Optional[str] = Field(None, description="공간 주소")
    thumbnail_url: Optional[str] = Field(None, description="이벤트/공간 대표 이미지 URL")


class EventReviewUserExperienceSummary(BaseModel):
    average_rating: Optional[float] = Field(None, description="이벤트 리뷰 평균 별점. 리뷰가 없으면 null")
    rating_denominator: int = Field(5, description="별점 만점")
    review_count: int = Field(0, description="이벤트 리뷰 수")
    positive_experience_rate: Optional[float] = Field(
        None,
        description="space_suitability=good_fit 리뷰 비율(%). 리뷰가 없으면 null",
    )
    average_stay_hours: Optional[float] = Field(
        None,
        description="이벤트 예약 시간 기준 평균 체류 시간. 이벤트 단위라 참여자별 체크아웃 시간이 없으면 예약 시간을 사용",
    )
    tags: List[str] = Field(default_factory=list, description="리뷰 분위기 키워드 상위 목록")


class EventReviewSummaryReviewItem(BaseModel):
    id: int = Field(..., description="리뷰 ID")
    event_id: int = Field(..., description="이벤트 ID")
    user_id: int = Field(..., description="리뷰 작성자 user id")
    reviewer_name: Optional[str] = Field(None, description="리뷰 작성자 닉네임")
    overall_experience_rating: int = Field(..., description="전반적 이벤트 경험 별점 1~5")
    space_suitability: str = Field(..., description="공간 적합도 canonical 값")
    atmosphere_keywords: List[str] = Field(default_factory=list, description="공간 분위기 키워드")
    one_line_comment: Optional[str] = Field(None, description="한 줄 코멘트")
    review_images: Optional[List[str]] = Field(None, description="리뷰 첨부 이미지 URL 목록")
    space_condition_review: Optional[EventRuntimeCheckoutConditionReview] = Field(
        None,
        description="이벤트 제안자 리뷰 첨부 사진의 공간 상태 AI 검토 결과",
    )
    created_at: Optional[str] = Field(None, description="리뷰 생성 시각 ISO 문자열")


class EventReviewSummaryResponse(BaseModel):
    event_id: int = Field(..., description="이벤트 ID")
    event: EventReviewSummaryEventInfo = Field(..., description="이벤트/공간 표시 정보")
    summary: str = Field(
        ...,
        description=(
            "이벤트 상세페이지의 '이벤트 요약' 문구. 현재는 서버 규칙 기반 요약이며, "
            "AI 요약 연동 전에도 FE가 바로 표시할 수 있는 자연어 문자열을 내려줍니다."
        ),
    )
    summary_source: Literal["server_rule", "apind"] = Field("server_rule", description="요약 생성 방식")
    user_experience: EventReviewUserExperienceSummary = Field(..., description="이용자 경험 집계")
    recent_reviews: List[EventReviewSummaryReviewItem] = Field(
        default_factory=list,
        description="이벤트 후기 전체 목록. 기존 응답 필드명은 호환성을 위해 recent_reviews로 유지합니다.",
    )


EventCompletionReviewDecision = Literal[
    "APPROVED",
    "REJECTED",
    "FACT_MATCHED",
    "SUPPLEMENT_REQUIRED",
    "ADDITIONAL_REVIEW_REQUIRED",
]


class EventCompletionReviewRelatedReviewStatus(BaseModel):
    review_type: Literal["SPACE_REVIEW", "EVENT_REVIEW"] = Field(..., description="SLM 리뷰 타입")
    submitted: bool = Field(..., description="해당 리뷰 제출 여부")
    reviewer_user_id: Optional[int] = Field(None, description="리뷰 작성 대상 user id")
    review: Optional[EventReviewSummaryReviewItem] = Field(None, description="제출된 리뷰 요약. 미제출이면 null")
    can_write: bool = Field(False, description="리뷰 미제출 상태라 작성 API 호출이 가능한지 여부")
    can_edit: bool = Field(False, description="제출된 리뷰가 수정 가능 기간 안에 있는지 여부")
    next_action: Literal["WRITE_REVIEW", "EDIT_REVIEW", "VIEW_REVIEW", "NONE"] = Field(
        ...,
        description="FE 라우팅 추천 액션. 제안자 공간 리뷰는 제안자 토큰으로 호출합니다.",
    )
    next_endpoint: Optional[str] = Field(None, description="next_action에 대응하는 API 경로")
    next_method: Optional[Literal["GET", "POST", "PATCH"]] = Field(None, description="next_endpoint 호출 메서드")


class EventCompletionReviewEventInfo(BaseModel):
    event_id: int = Field(..., description="이벤트 ID")
    title: str = Field(..., description="이벤트 제목")
    purpose: Optional[str] = Field(None, description="이벤트 설명/목적")
    activity_date: str = Field(..., description="이벤트 시작일 YYYY-MM-DD")
    activity_end_date: Optional[str] = Field(None, description="이벤트 종료일 YYYY-MM-DD")
    start_time: Optional[str] = Field(None, description="이벤트 시작 시각 HH:MM")
    end_time: Optional[str] = Field(None, description="이벤트 종료 시각 HH:MM")
    activity_start_at: Optional[datetime] = Field(None, description="이벤트 시작 시각 UTC")
    activity_end_at: Optional[datetime] = Field(None, description="이벤트 종료 시각 UTC")
    schedule_label: Optional[str] = Field(None, description="화면 표시용 일정 라벨")
    lifecycle_status: EventLifecycleStatus = Field(..., description="이벤트 라이프사이클 상태")
    expected_participants: int = Field(..., description="예상 참여 인원")
    proposer_id: int = Field(..., description="이벤트 제안자 user id")
    proposer_name: Optional[str] = Field(None, description="이벤트 제안자 닉네임")
    space_id: int = Field(..., description="공간 ID")
    space_name: Optional[str] = Field(None, description="공간명")
    space_address: Optional[str] = Field(None, description="공간 주소")
    thumbnail_url: Optional[str] = Field(None, description="이벤트/공간 대표 이미지 URL")


class EventCompletionReviewCheckoutResponse(EventRuntimeCheckoutResponse):
    submitted_by_user_id: Optional[int] = Field(None, description="체크아웃 증빙 제출자 user id")
    submitted_by_role: Optional[str] = Field(None, description="체크아웃 증빙 제출 역할")


class EventCompletionReviewDecisionOption(BaseModel):
    key: EventCompletionReviewDecision = Field(..., description="공간 사용 완료 확인 결과 키")
    label: str = Field(..., description="화면 표시 라벨")
    description: str = Field(..., description="화면 표시 설명")


class EventCompletionReviewRecord(BaseModel):
    decision: EventCompletionReviewDecision = Field(..., description="공간 제공자의 확인 결과")
    comment: Optional[str] = Field(None, description="보완 요청 또는 검토 코멘트")
    reviewed_by_user_id: int = Field(..., description="확인 결과 제출자 user id")
    reviewed_at: datetime = Field(..., description="확인 결과 제출 시각")


class EventCompletionReviewResponse(BaseModel):
    event_id: int = Field(..., description="이벤트 ID")
    event: EventCompletionReviewEventInfo = Field(..., description="상단 이벤트/공간 요약")
    checkout: Optional[EventCompletionReviewCheckoutResponse] = Field(
        None,
        description="대표 공간 사용 완료 증빙. 제안자 제출본을 우선하고 없으면 최신 제출본을 반환하며, 기존 클라이언트 호환용입니다.",
    )
    checkout_submissions: List[EventCompletionReviewCheckoutResponse] = Field(
        default_factory=list,
        description="이벤트의 모든 체크아웃 증빙 패키지. 최신 체크아웃 순으로 반환됩니다.",
    )
    user_experience: EventReviewUserExperienceSummary = Field(..., description="참여자 후기/반응 요약")
    recent_reviews: List[EventReviewSummaryReviewItem] = Field(
        default_factory=list,
        description="이벤트 후기 전체 목록. 기존 응답 필드명은 호환성을 위해 recent_reviews로 유지합니다.",
    )
    proposer_space_review: EventCompletionReviewRelatedReviewStatus = Field(
        ...,
        description=(
            "이벤트 제안자가 작성하는 공간 리뷰 상태. 작성/수정은 기존 "
            "POST/PATCH /api/events/{event_id}/review를 제안자 토큰으로 호출하면 SLM SPACE_REVIEW로 전달됩니다."
        ),
    )
    decision_options: List[EventCompletionReviewDecisionOption] = Field(default_factory=list, description="공간 제공자 선택지")
    provider_review: Optional[EventCompletionReviewRecord] = Field(None, description="공간 제공자가 이미 제출한 확인 결과")
    operating_result_status: Literal["NOT_RECORDED", "NORMAL", "PROBLEM", "INSUFFICIENT"] = Field(
        "NOT_RECORDED", description="종료 증빙 확인과 별개인 제공자의 실제 운영 결과 저장 상태")
    operating_result_revision: int = Field(0, ge=0, description="운영 결과 버전. 저장·정정 전 operating_result_endpoint에서 최신 버전을 확인")
    operating_result_required: bool = Field(True, description="제공자의 실제 조건·결과 입력 또는 보완 필요 여부. 종료 확인만으로 사용 사례를 자동 확정하지 않음")
    operating_result_endpoint: Optional[str] = Field(None, description="공간 제공자 전용 실제 운영 결과 GET/PUT 경로. PATCH completion-review의 operating_result로도 같은 트랜잭션에 저장 가능")


class EventCompletionReviewSubmitRequest(BaseModel):
    operating_result: Optional[OperatingCaseRequest] = Field(None, description="종료 확인과 별도인 실제 운영 결과. 입력 시 같은 트랜잭션에서 저장")
    decision: EventCompletionReviewDecision = Field(..., description="공간 사용 완료 확인 결과")
    comment: Optional[str] = Field(None, max_length=2000, description="공간 제공자 검토 의견. REJECTED 사유 필수 정책은 별도 확정 전입니다.")


class EventLiveIssueItemResponse(BaseModel):
    issue_id: int
    category: str = Field(..., description="이슈 카테고리 한글 라벨")
    category_code: Optional[str] = Field(None, description="이슈 카테고리 원본 코드. NOISE | TEMPERATURE | WIFI | SEAT | FOOD | ETC")
    title: str
    description: str
    status: IssueStatus = Field(..., description="이슈 상태(enum). NEW | IN_PROGRESS | RESOLVED | UNRESOLVABLE")
    reporter_name: Optional[str] = None
    reported_at: datetime
    is_urgent: bool = False
    status_label: Optional[str] = None
    status_dot_color: Optional[Literal["red", "yellow", "green", "blue", "gray"]] = None
    action_note: Optional[str] = Field(None, description="운영자가 전달한 조치 내용")
    handled_by_user_id: Optional[int] = Field(None, description="조치 담당자 user id")
    handled_by_name: Optional[str] = Field(None, description="조치 담당자 이름")
    handled_at: Optional[datetime] = Field(None, description="조치 시각")
    resolution_result: Optional[IssueResolutionResult] = Field(None, description="조치 결과")
    unresolvable_reason: Optional[str] = Field(None, description="조치 불가 사유")


class EventLiveIssueListResponse(BaseModel):
    items: List[EventLiveIssueItemResponse] = Field(default_factory=list)
    total_count: int = 0
    new_count: int = 0
    in_progress_count: int = 0
    done_count: int = 0


class EventIssueFormMetaResponse(BaseModel):
    event_id: int
    event_title: str
    space_name: str
    activity_date: str
    time_label: Optional[str] = None
    expected_participants: int
    issue_categories: List[str] = Field(default_factory=lambda: ["NOISE", "TEMPERATURE", "WIFI", "SEAT", "FOOD", "ETC"])


class EventIssueCreateRequest(BaseModel):
    category: str = Field(..., description="NOISE | TEMPERATURE | WIFI | SEAT | FOOD | ETC. 한글/소문자 별칭도 허용")
    title: str = Field(..., min_length=1, max_length=120)
    description: str = Field(..., min_length=1, max_length=2000)

    @model_validator(mode="after")
    def normalize_category(self) -> "EventIssueCreateRequest":
        self.category = normalize_event_issue_category(self.category, title=self.title, description=self.description)
        return self


class EventIssueCreateResponse(BaseModel):
    issue_id: int
    event_id: int
    status: IssueStatus = Field(..., description="생성 직후 상태(enum). 기본값 NEW")
    reported_at: datetime


class EventIssueProgressStep(BaseModel):
    key: str
    label: str
    done: bool
    highlighted: bool = False


class EventIssueDetailResponse(BaseModel):
    issue_id: int
    event_id: int
    category: str = Field(..., description="이슈 카테고리 한글 라벨")
    category_code: Optional[str] = Field(None, description="이슈 카테고리 원본 코드. NOISE | TEMPERATURE | WIFI | SEAT | FOOD | ETC")
    title: str
    description: str
    status: IssueStatus = Field(..., description="이슈 상태(enum). NEW | IN_PROGRESS | RESOLVED | UNRESOLVABLE")
    status_label: str
    status_theme: Literal["green", "orange", "red", "blue", "gray"] = "gray"
    reporter_user_id: int
    reporter_name: Optional[str] = None
    reported_at: datetime
    action_note: Optional[str] = None
    handled_by_user_id: Optional[int] = None
    handled_by_name: Optional[str] = None
    handled_at: Optional[datetime] = None
    resolution_result: Optional[IssueResolutionResult] = None
    unresolvable_reason: Optional[str] = None
    progress_steps: List[EventIssueProgressStep] = Field(default_factory=list)
    can_evaluate: bool = False
    my_evaluation_submitted: bool = False
    my_evaluation_result: Optional[Literal["SATISFIED", "NEEDS_IMPROVEMENT"]] = None
    my_evaluation_reasons: List[str] = Field(default_factory=list)
    my_evaluation_comment: Optional[str] = None


class EventIssueProcessRequest(BaseModel):
    status: Optional[Literal["IN_PROGRESS", "RESOLVED", "UNRESOLVABLE"]] = Field(
        None,
        description="운영자 처리 상태. IN_PROGRESS=조치중, RESOLVED=완료, UNRESOLVABLE=조치불가",
    )
    action_note: Optional[str] = Field(None, max_length=1000, description="조치 내용")
    resolution_result: Optional[IssueResolutionResult] = Field(
        None,
        description="조치 결과 선택값. FULLY_RESOLVED=완전 해결, PARTIALLY_RESOLVED=일부 개선, UNRESOLVABLE=조치 불가",
    )
    unresolvable_reason: Optional[str] = Field(None, max_length=1000, description="조치하지 못한 이유")


class EventIssueProcessResponse(BaseModel):
    issue_id: int
    event_id: int
    status: IssueStatus = Field(..., description="처리 후 이슈 상태(enum). NEW | IN_PROGRESS | RESOLVED | UNRESOLVABLE")
    action_note: Optional[str] = None
    resolution_result: Optional[str] = None
    unresolvable_reason: Optional[str] = None
    handled_by_user_id: int
    handled_at: datetime


class EventIssueEvaluationRequest(BaseModel):
    result: Literal["SATISFIED", "NEEDS_IMPROVEMENT"] = Field(..., description="조치 만족도")
    reasons: List[Literal["STILL_UNCOMFORTABLE", "PARTIAL_ONLY", "SLOW_RESPONSE", "OTHER"]] = Field(
        default_factory=list,
        description="불만족 사유(중복 선택 가능). result=NEEDS_IMPROVEMENT 일 때 사용",
    )
    comment: Optional[str] = Field(None, max_length=1000, description="추가 코멘트")


class EventIssueEvaluationResponse(BaseModel):
    issue_id: int
    event_id: int
    result: Literal["SATISFIED", "NEEDS_IMPROVEMENT"]
    reasons: List[str] = Field(default_factory=list)
    comment: Optional[str] = None
    evaluated_at: datetime
