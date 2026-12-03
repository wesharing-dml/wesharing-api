from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Literal

from app.schemas.booking_contact import BookingContact
from pydantic import BaseModel, Field


class DeliberationConflictPoint(BaseModel):
    title: str
    detail: str


class DeliberationSummarySections(BaseModel):
    overview: Optional[str] = None
    when_where: Optional[str] = None
    who: Optional[str] = None
    what: Optional[str] = None
    approval: Optional[str] = None


class DeliberationCreateRequest(BaseModel):
    event_id: int = Field(..., description="숙의를 생성할 이벤트 ID")
    proposal_content: str = Field(..., description="활동의 필요성과 조정/완화 대책을 적는 숙의 제안 내용")
    requester_notes: Optional[str] = Field(None, description="추가 메모")
    locale: Optional[str] = Field(None, description="AI 요약/조정 응답 희망 언어. ko 또는 en. 미전달 시 Accept-Language 또는 ko 사용")
    deadline_hours: int = Field(24, ge=1, le=168, description="피어 응답 마감 시간(기본 24시간)")
    peer_group_ids: List[int] = Field(
        default_factory=list,
        description=(
            "일반숙의 시 선택한 피어그룹 ID 목록. "
            "미전달/빈 배열이면 이벤트 공간 제공자가 해당 공간에 생성한 ACTIVE 피어그룹을 자동 매칭합니다. "
            "직접 전달하면 다른 공간의 그룹도 활성 상태이고 삭제되지 않았으면 요청할 수 있습니다. "
            "피어그룹 또는 피어 멤버가 없어도 공간 관리자는 항상 검토 대상에 포함됩니다."
        ),
    )


class LightAdjustmentItem(BaseModel):
    field_key: str = Field(..., description="조정 항목 키 (예: opening_hours, max_capacity)")
    current_value: Optional[Any] = Field(None, description="현재 값")
    proposed_value: Optional[Any] = Field(None, description="제안 값")
    reason: Optional[str] = Field(None, description="조정 사유")


class DeliberationLightAdjustmentSubmitRequest(BaseModel):
    proposal_content: Optional[str] = Field(None, description="숙의 제안 본문(수정 가능)")
    requester_notes: Optional[str] = Field(None, description="추가 메모")
    proposed_adjustments: List[LightAdjustmentItem] = Field(default_factory=list, description="제안자가 제출한 경량 조정 항목")


class DeliberationEvidenceSubmissionUpsertRequest(BaseModel):
    image_keys: List[str] = Field(
        ...,
        min_length=1,
        max_length=3,
        description="추가 증빙 이미지 파일 key 목록 (최소 1장, 최대 3장)",
    )
    action_note: Optional[str] = Field(None, description="전달한 조치 내용 또는 추가 설명")


class DeliberationEvidenceSubmissionResponse(BaseModel):
    id: int
    deliberation_id: int
    submitter_user_id: int
    status: str
    image_keys: List[str] = Field(default_factory=list)
    action_note: Optional[str] = None
    requested_at: Optional[datetime] = None
    submitted_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class DeliberationEvidenceRequestResponse(BaseModel):
    deliberation_id: int
    event_id: int
    event_title: str
    deliberation_status: str
    request_title: str
    request_description: Optional[str] = None
    requested_by_label: Optional[str] = None
    peer_group_names: List[str] = Field(default_factory=list)
    requested_at: Optional[datetime] = None
    deadline_at: Optional[datetime] = None
    min_image_count: int = 1
    max_image_count: int = 3
    can_submit: bool = True
    my_submission: Optional[DeliberationEvidenceSubmissionResponse] = None


class PeerEvidenceReviewOption(BaseModel):
    code: Literal["CONFIRMED", "PARTIAL_COMPLEMENT_REQUIRED", "ADDITIONAL_REVIEW_REQUIRED"]
    title: str
    description: str


class PeerEvidenceReviewSummaryItem(BaseModel):
    title: str
    detail: str
    item_type: Literal["TEXT", "IMAGE", "METRIC"] = "TEXT"


class PeerEvidenceReviewParticipantSignal(BaseModel):
    title: str
    value: str
    highlight: Optional[str] = None


class PeerEvidenceReviewParticipantReview(BaseModel):
    review_id: int = Field(..., description="이벤트 리뷰 ID")
    user_id: int = Field(..., description="리뷰 작성자 user id")
    reviewer_name: Optional[str] = Field(None, description="리뷰 작성자 닉네임")
    overall_experience_rating: int = Field(..., description="전반적 이벤트 경험 별점 1~5")
    space_suitability: str = Field(..., description="공간 적합도 canonical 값")
    atmosphere_keywords: List[str] = Field(default_factory=list, description="공간 분위기 키워드")
    one_line_comment: Optional[str] = Field(None, description="한 줄 코멘트")
    operation_adjustment_feedback: Optional[str] = Field(None, description="공간 사용 시 조정 필요 여부")
    created_at: Optional[datetime] = Field(None, description="리뷰 생성 시각")


class PeerEvidenceReviewDecisionResponse(BaseModel):
    decision: Optional[Literal["CONFIRMED", "PARTIAL_COMPLEMENT_REQUIRED", "ADDITIONAL_REVIEW_REQUIRED"]] = None
    comment: Optional[str] = None
    reason_tags: List[str] = Field(default_factory=list)
    submitted_at: Optional[datetime] = None


class PeerEvidenceReviewDetailResponse(BaseModel):
    deliberation_id: int
    event_id: int
    event_title: str
    event_status: str
    requested_at: Optional[datetime] = None
    deadline_at: Optional[datetime] = None
    review_status_label: str
    review_status_theme: Literal["green", "orange", "gray"] = "gray"
    host_proof_items: List[PeerEvidenceReviewSummaryItem] = Field(default_factory=list)
    participant_signals: List[PeerEvidenceReviewParticipantSignal] = Field(default_factory=list)
    participant_reviews: List[PeerEvidenceReviewParticipantReview] = Field(
        default_factory=list,
        description="참여자가 이벤트 종료 후 작성한 리뷰 목록. 증명패키지 화면에서 참여자 피드백/후기 표시용",
    )
    evidence_submission: Optional[DeliberationEvidenceSubmissionResponse] = None
    review_options: List[PeerEvidenceReviewOption] = Field(default_factory=list)
    selectable_reason_tags: List[str] = Field(
        default_factory=lambda: ["정리상태", "소음 관리", "시간 관리", "인원/밀집도", "규칙과의 적합성", "기타"]
    )
    my_review: Optional[PeerEvidenceReviewDecisionResponse] = None
    can_submit: bool = True


class PeerEvidenceReviewSubmitRequest(BaseModel):
    decision: Literal["CONFIRMED", "PARTIAL_COMPLEMENT_REQUIRED", "ADDITIONAL_REVIEW_REQUIRED"] = Field(
        ...,
        description="피어 확인/리뷰 결과",
    )
    comment: Optional[str] = Field(None, description="검토 메모 또는 보완/추가 확인 설명")
    reason_tags: List[str] = Field(default_factory=list, description="추가 확인/보완 필요 사유 태그")


class DeliberationLightReviewDecisionRequest(BaseModel):
    decision: Literal["approve", "rework_required"] = Field(..., description="공간등록자 검토 결정")
    review_comment: Optional[str] = Field(None, description="검토 메모/재검토 사유")


class DeliberationSpaceUsageRejectRequest(BaseModel):
    reject_reason: str = Field(..., min_length=1, max_length=1000, description="공간 사용 거절 사유(필수)")


class DeliberationLightReviewQueueItem(BaseModel):
    deliberation_id: int
    event_id: int
    space_id: int
    event_title: str
    space_name: str
    event_status: str
    deliberation_status: str
    mismatch_count: int = 0
    warn_count: int = 0
    fail_count: int = 0
    requested_at: Optional[datetime] = None
    deadline_at: Optional[datetime] = None


class DeliberationLightReviewQueueResponse(BaseModel):
    items: List[DeliberationLightReviewQueueItem] = Field(default_factory=list)
    total_count: int = 0


class DeliberationLightReviewDetailResponse(BaseModel):
    deliberation: "DeliberationResponse"
    event_status: str
    proposal_check_status: Optional[str] = None
    mismatch_count: int = 0
    proposal_check_result: Optional[Dict[str, Any]] = None
    risk_assess_result: Optional[Dict[str, Any]] = None


class LightReviewProposalViewEventCard(BaseModel):
    event_id: int
    deliberation_id: int
    event_title: str
    space_name: Optional[str] = None
    schedule_label: Optional[str] = None
    thumbnail_url: Optional[str] = None
    lifecycle_status: Optional[str] = None


class LightReviewProposalProgress(BaseModel):
    status_label: str
    status_description: Optional[str] = None
    remaining_seconds: int = 0
    remaining_time_label: Optional[str] = None


class LightReviewProposalChangeItem(BaseModel):
    field_key: str = Field(
        ...,
        description="변경 항목 키. 예: opening_hours, max_capacity, equipment_types, food_policy, alcohol_policy, noise_level",
    )
    label: str = Field(..., description="FE 표시용 한글 라벨")
    current_value: Optional[str] = Field(None, description="현재 공간/규칙 기준 값")
    proposed_value: Optional[str] = Field(None, description="이벤트 제안 또는 조정안 기준 제안 값")
    reason: Optional[str] = Field(None, description="조정 사유 또는 정책 체크 사유")


class LightReviewProposalVersionCard(BaseModel):
    version_label: str
    opening_hours: Optional[str] = None
    max_capacity: Optional[int] = None
    changes: List[str] = Field(default_factory=list)
    change_items: List[LightReviewProposalChangeItem] = Field(
        default_factory=list,
        description="현재/제안 값을 구조화한 변경 항목. 기존 changes 문자열 리스트와 함께 제공",
    )


class LightReviewProposalViewResponse(BaseModel):
    reservation_contact: BookingContact | None = None
    event_card: LightReviewProposalViewEventCard
    progress: LightReviewProposalProgress
    proposal_comment: Optional[str] = None
    rework_reason: Optional[str] = Field(
        None,
        description="공간 제공자가 재검토를 요청한 사유. 재검토 알림/화면에서 그대로 표시한다.",
    )
    rejection_reason: Optional[str] = Field(
        None,
        description="공간 제공자가 최종 거절한 사유. 거절 알림/화면에서 그대로 표시한다.",
    )
    current_version: LightReviewProposalVersionCard
    proposed_version: LightReviewProposalVersionCard
    viewer_role: Literal["proposer", "space_owner", "participant", "guest"] = Field(
        "guest",
        description="현재 로그인 사용자 기준 역할. proposer=이벤트 제안자, space_owner=공간 등록자, participant=참여자, guest=기타",
    )
    can_submit_light_adjustment: bool = Field(False, description="현재 사용자가 경량숙의 조정안을 제출할 수 있는지 여부")
    can_review_light_adjustment: bool = Field(False, description="현재 사용자가 경량숙의 승인/재검토 결정을 할 수 있는지 여부")
    can_reject_space_usage: bool = Field(
        False,
        description="현재 공간 제공자가 결제 전 활성 경량숙의에서 공간 사용을 최종 거절할 수 있는지 여부",
    )
    next_step_for_viewer: Optional[Literal["SUBMIT_LIGHT_ADJUSTMENT", "REVIEW_LIGHT_ADJUSTMENT", "WAIT_OWNER_REVIEW", "PAYMENT", "NONE"]] = Field(
        None,
        description="현재 사용자 기준 다음 화면/행동. 이벤트 제안자는 승인 화면으로 보내면 안 되며, 승인 후 PAYMENT를 사용한다.",
    )
    rule_application_mode: Literal["EVENT_EXCEPTION", "SPACE_RULE_VERSION"] = Field(
        "EVENT_EXCEPTION",
        description="승인된 경량 조정안 적용 방식. 현재는 EVENT_EXCEPTION으로, 공간 규칙 원본은 변경하지 않고 이벤트 한정 예외로 저장한다.",
    )


class PeerGroupMemberInput(BaseModel):
    user_id: int
    role: str = "MEMBER"


class PeerGroupCreateRequest(BaseModel):
    space_id: Optional[int] = Field(
        None,
        description="피어그룹의 기반/대표 공간 ID(옵션). 해당 공간에서 생성된 그룹임을 나타내는 값이며, 이 그룹이 그 공간에만 속한다는 의미는 아닙니다.",
    )
    group_name: str
    description: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    address: Optional[str] = None
    members: List[PeerGroupMemberInput] = Field(default_factory=list)


class PeerGroupMemberResponse(BaseModel):
    user_id: int
    role: str
    status: str
    nickname: Optional[str] = Field(None, description="멤버 닉네임")


class PeerGroupMemberDetailResponse(PeerGroupMemberResponse):
    nickname: Optional[str] = None
    email: Optional[str] = None
    profile_image: Optional[str] = None
    score: Optional[float] = None
    level: Optional[int] = None


class PeerGroupResponse(BaseModel):
    id: int
    space_id: Optional[int] = Field(
        None,
        description="하위 호환용 필드. 피어그룹의 기반/대표 공간 ID이며, 이 그룹이 해당 공간에만 사용된다는 의미는 아닙니다.",
    )
    base_space_id: Optional[int] = Field(
        None,
        description="피어그룹의 기반/대표 공간 ID. 같은 피어그룹이 여러 이벤트/숙의 요청에 재사용될 수 있습니다.",
    )
    created_by_user_id: Optional[int] = Field(None, description="피어그룹 생성자 user id")
    is_created_by_me: bool = Field(False, description="내가 생성한 피어그룹인지 여부")
    is_joined_by_me: bool = Field(False, description="내가 현재 가입(활성 멤버)한 피어그룹인지 여부")
    group_name: str
    description: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    address: Optional[str] = None
    member_count: int = 0
    members: List[PeerGroupMemberResponse] = Field(default_factory=list)


class PeerGroupListResponse(BaseModel):
    items: List[PeerGroupResponse] = Field(default_factory=list)
    total_count: int = 0


class PeerGroupMemberListResponse(BaseModel):
    peer_group_id: int
    items: List[PeerGroupMemberDetailResponse] = Field(default_factory=list)
    total_count: int = 0


class PeerGroupRecommendationResponse(PeerGroupResponse):
    recommendation_score: float = Field(0.0, description="이벤트 제안 기준 추천 점수")
    matched_reasons: List[str] = Field(default_factory=list, description="추천/매칭 근거")


class PeerGroupRecommendationListResponse(BaseModel):
    event_id: int
    query: Optional[str] = None
    items: List[PeerGroupRecommendationResponse] = Field(default_factory=list)
    total_count: int = 0


class PeerGroupUserCandidateResponse(BaseModel):
    user_id: int
    nickname: Optional[str] = None
    email: Optional[str] = None


class PeerGroupUserCandidateListResponse(BaseModel):
    items: List[PeerGroupUserCandidateResponse] = Field(default_factory=list)
    total_count: int = 0


class PeerGroupMemberBulkAddRequest(BaseModel):
    user_ids: List[int] = Field(default_factory=list, description="초대/등록할 사용자 ID 목록")
    role: str = Field("MEMBER", description="등록 역할. 기본 MEMBER")


class PeerGroupMemberBulkAddResponse(BaseModel):
    peer_group_id: int
    added_user_ids: List[int] = Field(default_factory=list)
    invited_user_ids: List[int] = Field(default_factory=list, description="초대 대기 상태로 생성된 사용자 ID 목록")
    skipped_user_ids: List[int] = Field(default_factory=list)
    total_member_count: int = 0


class PeerGroupMemberSingleAddRequest(BaseModel):
    user_id: int = Field(..., description="등록할 사용자 ID")
    role: Literal["ADMIN", "LEADER", "MEMBER"] = Field("MEMBER", description="등록 역할")


class PeerGroupMemberSingleAddResponse(BaseModel):
    peer_group_id: int
    user_id: int
    role: str
    status: str
    total_member_count: int


class PeerGroupMemberRemoveResponse(BaseModel):
    peer_group_id: int
    user_id: int
    removed: bool
    total_member_count: int


class PeerGroupDeleteResponse(BaseModel):
    peer_group_id: int
    deleted: bool


class PeerGroupJoinRequestCreateRequest(BaseModel):
    motivation: Optional[str] = Field(None, description="신청 동기")
    skills: List[str] = Field(default_factory=list, description="관련 경력/재능 태그")
    note: Optional[str] = Field(None, description="추가 메모")


class PeerGroupJoinRequestDecisionRequest(BaseModel):
    decision: Literal["APPROVE", "REJECT"] = Field(..., description="승인/반려 결정")
    review_comment: Optional[str] = Field(None, description="검토 코멘트")


class PeerGroupInvitationDecisionRequest(BaseModel):
    decision: Literal["ACCEPT", "REJECT"] = Field(..., description="초대 수락/거절 결정")
    review_comment: Optional[str] = Field(None, description="응답 메모")


class PeerGroupJoinRequestResponse(BaseModel):
    request_id: int
    peer_group_id: int
    user_id: int
    applicant_nickname: Optional[str] = None
    applicant_email: Optional[str] = None
    status: Literal["PENDING", "APPROVED", "REJECTED"]
    request_type: Literal["JOIN_REQUEST", "INVITATION"] = "JOIN_REQUEST"
    requested_role: str = "MEMBER"
    invited_by_user_id: Optional[int] = None
    motivation: Optional[str] = None
    skills: List[str] = Field(default_factory=list)
    note: Optional[str] = None
    review_comment: Optional[str] = None
    reviewed_by_user_id: Optional[int] = None
    reviewed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    deep_link: Optional[str] = Field(None, description="앱 커스텀 스킴 링크. 예: wesharing://peer-group/{group_id}/invite/{request_id}")
    universal_link: Optional[str] = Field(None, description="Universal/App Link 웹 링크. 예: https://wesharing.co.kr/peer-group/{group_id}/invite/{request_id}")
    open_link: Optional[str] = Field(None, description="브라우저/카카오톡 fallback용 앱 열기 링크. 예: https://wesharing.co.kr/open/peer-group/{group_id}/invite/{request_id}")


class PeerGroupInvitationDetailResponse(BaseModel):
    invitation: PeerGroupJoinRequestResponse
    peer_group: PeerGroupResponse
    permission_descriptions: List[str] = Field(
        default_factory=lambda: [
            "새로운 규칙 제안 권한",
            "규칙 제안에 대한 투표 권한",
            "피어 그룹 전용 대시보드 접근",
        ],
        description="PEER-INV-02 피어 그룹 소개 영역에 표시할 권한 설명",
    )
    eligibility_requirements: List[str] = Field(
        default_factory=lambda: ["이벤트 참여", "피드백 제출", "유용한 의견"],
        description="PEER-INV-02 초대 자격 요건 표시 항목",
    )
    active_proposal_count: int = Field(0, description="현재 피어그룹과 연결된 진행 중 숙의/제안 수")


class PeerGroupJoinRequestListResponse(BaseModel):
    items: List[PeerGroupJoinRequestResponse] = Field(default_factory=list)
    total_count: int = 0


class PeerOpinionDraftRequest(BaseModel):
    checklist_selection: List[str] = Field(default_factory=list, description="체크한 검토 항목 키")
    ecs_opinion: Optional[str] = Field(None, description="ECS 의견")
    concerns: Optional[str] = Field(None, description="핵심 우려사항")
    suggestions: Optional[str] = Field(None, description="제안")
    step: int = Field(1, ge=1, le=5, description="FE 단계 저장")


class PeerOpinionSubmitRequest(PeerOpinionDraftRequest):
    pass


class PeerOpinionResponse(BaseModel):
    deliberation_id: int
    peer_user_id: int
    status: str
    draft_payload: Optional[Dict[str, Any]] = None
    submitted_payload: Optional[Dict[str, Any]] = None
    submitted_at: Optional[datetime] = None


class PeerOpinionListResponse(BaseModel):
    items: List[PeerOpinionResponse] = Field(default_factory=list)
    total_count: int = 0


class PeerDeliberationSummaryResponse(BaseModel):
    review_closed: bool = Field(False, description="의견 수집이 종료되어 조회만 가능한지 여부")
    review_status_label: Optional[str] = Field(None, description="종료된 조정의 화면 표시 문구")
    can_submit_peer_opinion: bool = Field(False, description="배정된 피어가 현재 의견을 저장·제출할 수 있는지 여부")
    deliberation: "DeliberationResponse"
    event_status: str
    proposal_check_result: Optional[Dict[str, Any]] = None
    risk_assess_result: Optional[Dict[str, Any]] = None
    my_opinion: Optional[PeerOpinionResponse] = None


class GeneralDeliberationAggregateResponse(BaseModel):
    deliberation_id: int
    session_id: str
    status: str
    total_required: int
    submitted_count: int
    summary: Optional[str] = None
    raw_response: Optional[Dict[str, Any]] = None


class ProposerOptionItem(BaseModel):
    option_code: Literal["A", "B"] = Field(..., description="제안자 선택 옵션 코드")
    title: str = Field(..., description="옵션 제목")
    description: Optional[str] = Field(None, description="옵션 설명")
    details: List[str] = Field(default_factory=list, description="옵션 상세 항목 목록")


class ProposerDeliberationReviewResponse(BaseModel):
    deliberation_id: int
    event_id: int
    status: str
    proposal_summary: Optional[Dict[str, Any]] = Field(None, description="SLM /deliberation-proposals/summarize 결과")
    ecs_summary: Optional[Dict[str, Any]] = Field(None, description="SLM /deliberation-proposals/ecs/summarize 결과")
    option_summary: Optional[Dict[str, Any]] = Field(None, description="SLM 옵션 A/B 생성 응답의 summary. 제안자 옵션 선택 화면의 요약 표시용")
    options: List[ProposerOptionItem] = Field(default_factory=list, description="제안자 선택 옵션(A/B)")
    selected_option: Optional[str] = Field(None, description="A | B")
    selected_option_note: Optional[str] = None
    selected_at: Optional[datetime] = None


class ProposerOptionSelectRequest(BaseModel):
    selected_option: Literal["A", "B"] = Field(..., description="선택 옵션")
    note: Optional[str] = Field(None, description="제안자 메모")


class GeneralDeliberationProviderDecisionRequest(BaseModel):
    decision: Literal["PROCEED", "CONDITIONAL_PROCEED", "REJECT"] = Field(
        ...,
        description="공간 제공자 최종 결정. 조건부 진행은 B안에서만 사용할 수 있습니다.",
    )
    condition_content: Optional[str] = Field(None, max_length=2000, description="조건 내용. 조건부 진행 시 필수")
    condition_scope: Optional[str] = Field(None, max_length=1000, description="적용 대상 또는 범위. 조건부 진행 시 필수")
    comment: Optional[str] = Field(None, max_length=2000, description="공간 제공자 검토 메모")


class GeneralDeliberationConditionConsentRequest(BaseModel):
    consent: bool = Field(..., description="조건 동의 여부. 거절하면 제안은 즉시 철회됩니다.")


class PeerSelectedOptionViewResponse(BaseModel):
    reservation_contact: BookingContact | None = None
    deliberation_id: int
    event_id: int
    selected_option: Optional[str] = None
    selected_option_note: Optional[str] = None
    selected_at: Optional[datetime] = None
    proposer_id: int
    proposer_name: Optional[str] = None
    option_summary: Optional[Dict[str, Any]] = Field(None, description="SLM 옵션 A/B 생성 응답의 summary")
    options: List[ProposerOptionItem] = Field(default_factory=list, description="선택 가능한 옵션 A/B 상세 카드")
    selected_option_detail: Optional[ProposerOptionItem] = Field(None, description="제안자가 선택한 옵션의 상세 카드")


class D9AppliedRuleCard(BaseModel):
    title: str
    badge: Optional[str] = None
    description: Optional[str] = None


class D9ReviewResultCard(BaseModel):
    title: str
    status_label: str
    description: Optional[str] = None


class D9ActivityPreview(BaseModel):
    title: str
    categories: List[str] = Field(default_factory=list)
    schedule_date: Optional[str] = None
    schedule_time: Optional[str] = None
    expected_participants: Optional[int] = None
    equipment_types: List[str] = Field(default_factory=list)
    noise_level: Optional[str] = None
    food_policy: Optional[str] = None
    alcohol_policy: Optional[str] = None
    description: Optional[str] = None


class D9ProposalFinalPreviewResponse(BaseModel):
    deliberation_id: int
    event_id: int
    selected_option: Optional[str] = None
    selected_option_note: Optional[str] = None
    selected_at: Optional[datetime] = None
    template_name: Optional[str] = None
    applied_rule_card: Optional[D9AppliedRuleCard] = None
    review_result_card: Optional[D9ReviewResultCard] = None
    current_version: Optional[LightReviewProposalVersionCard] = Field(
        None,
        description="기존 제안 이벤트 조건 기준 버전 카드. 일반숙의 D9 버전 비교용",
    )
    proposed_version: Optional[LightReviewProposalVersionCard] = Field(
        None,
        description="선택 옵션 조정 이벤트 조건 기준 버전 카드. 일반숙의 D9 버전 비교용",
    )
    activity_preview: D9ActivityPreview
    risk_score: Optional[float] = None
    risk_class: Optional[str] = None
    can_apply_activity: bool = False


class DeliberationResponse(BaseModel):
    reservation_contact: BookingContact | None = None
    id: int
    event_id: int
    space_id: int
    proposer_id: int
    status: str
    risk_score: Optional[float] = None
    risk_class: Optional[str] = None
    proposal_content: str
    requester_notes: Optional[str] = None
    summary_title: Optional[str] = None
    summary: Optional[DeliberationSummarySections] = None
    approval_context: Optional[Dict[str, Any]] = None
    conflict_points: List[DeliberationConflictPoint] = Field(default_factory=list)
    event_summary_snapshot: Optional[Dict[str, Any]] = None
    space_rule_summary: List[Dict[str, Any]] = Field(default_factory=list)
    peer_group_snapshot: Optional[Dict[str, Any]] = None
    peer_response_target_count: int = 0
    peer_response_count: int = 0
    progress_percentage: float = 0.0
    viewer_role: Optional[Literal["proposer", "space_owner", "participant", "guest"]] = Field(None, description="현재 사용자 기준 역할. viewer context가 없는 내부 변환에서는 null 가능")
    can_submit_light_adjustment: bool = Field(False, description="현재 사용자가 경량숙의 조정안을 제출할 수 있는지 여부")
    can_review_light_adjustment: bool = Field(False, description="현재 사용자가 경량숙의 승인/재검토를 할 수 있는지 여부")
    can_submit_provider_decision: bool = Field(False, description="현재 공간 제공자가 함께조정 최종 결정을 제출할 수 있는지 여부")
    can_submit_condition_consent: bool = Field(False, description="현재 제안자가 B안 조건부 진행에 동의 또는 거절할 수 있는지 여부")
    can_reject_space_usage: bool = Field(False, description="공간제공자가 현재 초기 거절 가능한지 여부. 함께조정 REQUESTED/IN_REVIEW에서만 true이며 최종 결정 대기는 기존 provider-decision 사용")
    rejection_stage: Optional[Literal["INITIAL", "FINAL"]] = Field(None, description="거절 처리 단계")
    rejection_reason: Optional[str] = Field(None, description="공간제공자의 필수 거절 사유")
    next_step_for_viewer: Optional[str] = Field(None, description="현재 사용자 기준 다음 행동 힌트")
    requested_at: Optional[datetime] = None
    deadline_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True
