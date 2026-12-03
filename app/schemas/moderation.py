from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field, field_validator

TargetType = Literal['EVENT_REVIEW','SPACE_REVIEW','LIVE_FEEDBACK','ACTION_NOTE','PROFILE']

class ModerationTarget(BaseModel):
    target_type: TargetType
    target_id: int = Field(gt=0, description='후기/이슈 ID. PROFILE은 대상 사용자 ID. ACTION_NOTE는 조치가 저장된 이슈 ID')

class ModerationCreateRequest(ModerationTarget):
    reason: str = Field(min_length=1, max_length=10000, description='공백 제외 1자부터 500자까지. 서버에서 검증')

class BlockUserRequest(BaseModel):
    target_user_id: int = Field(gt=0)
    reason: str = Field(min_length=1, max_length=10000)
    origin: ModerationTarget | None = None

class ModerationCaseResponse(BaseModel):
    id: int
    kind: Literal['REPORT','BLOCK']
    target_type: TargetType
    target_id: int
    target_user_id: int
    status: Literal['RECEIVED','REVIEWING','COMPLETED']
    created_at: datetime

class BlockResponse(BaseModel):
    blocked: bool
    target_user_id: int
    case_id: int | None = None
    ended_events: list[int] = Field(default_factory=list)
    ended_participants: list[int] = Field(default_factory=list)

class TargetActionsResponse(ModerationTarget):
    author_user_id: int
    can_report: bool
    can_block: bool
    blocked_by_me: bool

class ActivityAccessResponse(BaseModel):
    signup_pending: bool
    required_consent_missing: bool
    missing_term_keys: list[str]
    age_confirmation_required: bool
    age_over_14_confirmed_at: datetime | None
    upcoming: list[dict]
    required_documents: list[dict]
    sanctions: list[dict]
    general_activity_allowed: bool

class AppealRequest(BaseModel):
    reason: str = Field(min_length=1,max_length=10000)
