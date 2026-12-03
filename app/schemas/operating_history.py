from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Food = Literal["없음", "간단한 다과", "음식 조리"]
Alcohol = Literal["없음", "제한적 음주", "있음"]
RuleField = Literal["max_capacity", "operation_start", "operation_end", "food_policy_code", "alcohol_policy_code"]


class EvidenceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["CHECKOUT", "REVIEW", "ISSUE"]
    id: int = Field(gt=0)


class ActualOperatingConditions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    participants: int = Field(ge=0, le=100000)
    start_at: datetime = Field(description="실제 시작 시각. UTC offset 필수")
    end_at: datetime = Field(description="실제 종료 시각. UTC offset 필수")
    food: Food = Field(description="전송값 간단한 다과 유지. 신규 표시명: 간단한 다과·식사")
    alcohol: Alcohol
    amplified_audio: bool

    @model_validator(mode="after")
    def validate_window(self):
        if self.start_at.tzinfo is None or self.end_at.tzinfo is None or self.end_at <= self.start_at:
            raise ValueError("실제 시작·종료는 시간대가 있는 유효한 구간이어야 합니다.")
        return self


class OperatingProblem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issue_id: int = Field(gt=0, description="해당 모임의 기존 이슈 ID. S4 반영 여부는 서버에서 판단")
    type: Literal["TIME", "CAPACITY", "NOISE", "CLEANUP", "RESTORATION", "DAMAGE", "SAFETY"]
    reason: str = Field(min_length=1, max_length=1000)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=30)
    affected_user_ids: list[int] | None = Field(None, max_length=10000, description="확인된 영향 인원. 미확인 시 null")


class OperatingOpinion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: RuleField
    direction: Literal["RELAX", "TIGHTEN"]
    source: EvidenceRef = Field(description="규칙 변경 의견 집계는 REVIEW 후기만 사용하며 같은 모임은 1건으로 계산합니다. CHECKOUT·ISSUE 연결은 이전 입력 호환을 위해 저장하지만 의견 집계에서는 제외합니다. 원문 복제 금지")


class OperatingCaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, description="최초 저장 0, 정정은 GET에서 받은 현재 revision")
    outcome: Literal["NORMAL", "PROBLEM", "INSUFFICIENT"]
    actual: ActualOperatingConditions | None = None
    reason: str | None = Field(None, max_length=1000)
    evidence: list[EvidenceRef] = Field(default_factory=list, max_length=50)
    problems: list[OperatingProblem] = Field(default_factory=list, max_length=30)
    opinions: list[OperatingOpinion] = Field(default_factory=list, max_length=30)
    correction_reason: str | None = Field(None, max_length=1000)
    needs_reconfirmation: bool = Field(False, description="근거 재확인 필요. 원본 부족 시 향후 비교에서 제외")

    @model_validator(mode="after")
    def required_facts(self):
        if self.outcome != "INSUFFICIENT" and (self.actual is None or not self.evidence):
            raise ValueError("운영 확정에는 실제 조건과 기존 증빙 연결이 필요합니다.")
        if self.outcome == "NORMAL" and self.actual and self.actual.participants == 0:
            raise ValueError("미실행 모임을 정상 운영으로 확정할 수 없습니다.")
        if self.outcome in {"INSUFFICIENT", "PROBLEM"} and not (self.reason or "").strip():
            raise ValueError("확인 부족·문제 발생 사유를 입력해주세요.")
        if self.outcome == "PROBLEM" and not self.problems:
            raise ValueError("확인된 문제 유형·사유·이슈·근거가 필요합니다.")
        if self.outcome != "PROBLEM" and self.problems:
            raise ValueError("문제 정보는 문제 발생 결과에서만 입력합니다.")
        if self.expected_revision and not (self.correction_reason or "").strip():
            raise ValueError("정정 사유가 필요합니다.")
        return self


class OperatingProblemResult(BaseModel):
    issue_id: int
    type: str
    reason: str
    evidence: list[EvidenceRef]
    affected_person_count: int | None = None


class OperatingCaseFacts(BaseModel):
    event_id: int
    space_id: int
    revision: int
    outcome: Literal["NORMAL", "PROBLEM", "INSUFFICIENT"]
    actual: ActualOperatingConditions | None = None
    approved: dict[str, Any] | None = None
    reason: str | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)
    problems: list[OperatingProblemResult] = Field(default_factory=list)
    opinions: list[OperatingOpinion] = Field(default_factory=list)
    correction_reason: str | None = None
    needs_reconfirmation: bool = False
    categories: list[str] = Field(default_factory=list)
    confirmed_by: int
    confirmed_at: datetime
    rule_revision: dict[str, Any] | None = None
    rule_verified: bool = False
    structural_context: dict[str, Any] | None = None
    food_semantics: str | None = None
    confirmed_problem_refs: list[dict[str, Any]] = Field(default_factory=list)
    affected_person_count: int | None = None
    opinion_refreshed_at: datetime | None = None


class OperatingResultResponse(BaseModel):
    event_id: int
    revision: int
    result: OperatingCaseFacts | None = None
    history: list[OperatingCaseFacts] = Field(default_factory=list)
    approved_conditions: dict[str, Any] | None = None
    rule_revision: dict[str, Any] | None = None
    historical_conditions_verified: bool = False
    expires_at: str | None = None
    policy_version: str


class SeriousIssueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=0)
    category: Literal["LIFE_SAFETY", "FIRE", "MAJOR_DAMAGE"]
    fact_confirmed: bool = Field(True, description="사실 확인 취소도 이 API에서 별도 사유·근거로 처리. 운영 결과 정정과 분리")
    remediation_completed: bool = False
    reason: str = Field(min_length=1, max_length=1000)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=30)


class OperatingFactStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=0)
    cancelled: bool
    reason: str = Field(min_length=1, max_length=1000)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=30)


class OperatingLimitsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_capacity: int | None = Field(None, ge=1, le=100000)
    earliest_start: str | None = Field(None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    latest_end: str | None = Field(None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    alcohol_max: Literal["NO_ALCOHOL", "LIMITED_ALCOHOL", "ALCOHOL_ALLOWED"] | None = None
    reason: str = Field(min_length=1, max_length=1000)
    verification_id: int = Field(gt=0, description="해당 공간의 승인된 검증 ID. 원문·사진은 복제하지 않음")


class OperatingCollectionSummary(BaseModel):
    completed_event_count: int = Field(ge=0, description="같은 공간에서 예약 종료 시각이 확인된 최근 180일 종료 모임 수. 현재 평가 모임 제외")
    recorded_result_count: int = Field(ge=0, description="위 종료 모임 중 보관 중인 제공자 운영 결과가 있는 모임 수. 비교 적합 사례 수와 다름")
    pending_result_count: int = Field(ge=0, description="실제 운영 결과가 아직 저장되지 않은 모임 수. NORMAL/PROBLEM/INSUFFICIENT로 추정하지 않음")
    message: str | None = None


class OperatingReferenceResponse(BaseModel):
    evaluation_id: int | None = None
    policy_version: str
    status: Literal["APPLIED", "HOLD", "NO_CASES", "INSUFFICIENT", "BASE_SCORE_UNAVAILABLE"]
    base_safety_score: float | None
    reference_safety_score: float | None
    risk_adjustment: int
    displayed_delta: float
    counts: dict[str, int]
    evaluated_at: str
    expires_at: str
    cases: list[dict[str, Any]] = Field(default_factory=list, description="제공자에게만 공개하는 사례 ID·포함·제외 사유")
    collection: OperatingCollectionSummary | None = Field(None, description="사용 사례 수집 상태. 비교 조건 충족 건수와 구분하며 미입력 결과는 점수에 반영하지 않음")
    affects_approval_or_payment: bool = False


class OperatingSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str
    value: int | str | None = Field(None, description="생략 시 서버 제안값. 수정 시 허용 범위·근거를 다시 검증")


class OperatingDecisionFields(BaseModel):
    request_id: UUID | None = Field(None, description="운영 사례 제안 결정 필수. 동일 UUID·동일 본문 재시도는 기존 결과 반환")
    evidence_version: str | None = Field(None, description="상세 GET에서 확인한 최신 근거 식별값")
    baseline_revision_id: int | None = None
    selected_items: list[OperatingSelection] = Field(default_factory=list, max_length=20)
