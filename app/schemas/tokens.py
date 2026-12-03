from app.utils.enum_util import BaseEnum
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime


class TokenType(BaseEnum):
    """토큰 유형"""

    PRESENCE = "PRESENCE"  # 참여 토큰 (물리적 출석 증명)
    CARE = "CARE"  # 돌봄 토큰 (기여·관리 행동 증명)


class TokenSource(BaseEnum):
    """토큰 발급 출처"""

    # Presence Token 출처 (자동 발급)
    EVENT_CHECKIN = "EVENT_CHECKIN"  # 이벤트 체크인 (정책 2.0: +1.5)
    EVENT_PARTICIPATION_TIME = "EVENT_PARTICIPATION_TIME"  # 플랫폼 3.0 확장 후보
    SPACE_VISIT = "SPACE_VISIT"  # 플랫폼 3.0 확장 후보
    EVENT_COMPLETION = "EVENT_COMPLETION"  # 이벤트 참석 완료 (정책 2.0: +2.5)
    ON_TIME_ARRIVAL = "ON_TIME_ARRIVAL"  # 정시 도착 (1회 = +1)
    CONSECUTIVE_PARTICIPATION = "CONSECUTIVE_PARTICIPATION"  # 연속 참여 스트릭 (3회 연속 = +5)
    MONTHLY_ACTIVITY = "MONTHLY_ACTIVITY"  # 월간 활동 일수 (10일+ = +10)
    COMMUNITY_EVENT = "COMMUNITY_EVENT"  # 커뮤니티 이벤트 참여 (1회 = +2)

    # Care Token 출처 (수동/반자동 발급, 승인 필요)
    POST_EVENT_CLEANING = "POST_EVENT_CLEANING"  # 복원 인증/이벤트 후 청소 (정책 2.0: +8)
    SPACE_MAINTENANCE = "SPACE_MAINTENANCE"  # 공간 유지보수 (+10)
    CONFLICT_MEDIATION = "CONFLICT_MEDIATION"  # 갈등 해결 중재 (+15)
    DETAILED_FEEDBACK = "DETAILED_FEEDBACK"  # 상세 피드백 제공 (+3, 200자+)
    POSITIVE_RATING = "POSITIVE_RATING"  # 긍정 평가 받기 (+5, 90점+)
    SUCCESSFUL_GUARANTEE = "SUCCESSFUL_GUARANTEE"  # 보증인 역할 성공 (정책 2.0에서는 비점수 신호)
    PEER_ENDORSEMENT_SUCCESS = "PEER_ENDORSEMENT_SUCCESS"  # 공간 진위 검증 보증 성공 (정책 2.0: +3)
    RULE_IMPROVEMENT = "RULE_IMPROVEMENT"  # 규칙 개선 제안 (+8)
    NEW_MEMBER_ONBOARDING = "NEW_MEMBER_ONBOARDING"  # 신규 멤버 온보딩 (+10)
    COST_SAVING_IDEA = "COST_SAVING_IDEA"  # 비용 절감 아이디어 (+12)
    COMMUNITY_CONTENT = "COMMUNITY_CONTENT"  # 커뮤니티 콘텐츠 기여 (+5)
    EMERGENCY_RESPONSE = "EMERGENCY_RESPONSE"  # 긴급 상황 대응 (+25)
    ENVIRONMENTAL_ACTIVITY = "ENVIRONMENTAL_ACTIVITY"  # 환경 개선 활동 (+8)


class TokenResponse(BaseModel):
    """토큰 응답 (조회용)"""

    id: int
    user_id: int
    token_type: TokenType
    source: TokenSource
    amount: float
    booking_id: Optional[int] = None
    space_id: Optional[int] = None
    approver_id: Optional[int] = None
    approver_role: Optional[str] = None
    evidence: Optional[dict] = None
    token_metadata: Optional[dict] = None
    created_at: datetime

    class Config:
        from_attributes = True


class UserTokenSummary(BaseModel):
    """사용자 토큰 요약"""

    user_id: int
    total_presence_tokens: float = Field(0.0, description="총 Presence Token")
    total_care_tokens: float = Field(0.0, description="총 Care Token")
    score: float = Field(0.0, description="정책 2.0 Score = -10 + 점수 반영 Presence + 점수 반영 Care")
    level: int = Field(1, description="현재 레벨 (1: Newcomer, 2: Active Member, 3: Community Pillar)")
    level_name: str = Field("Newcomer", description="레벨 이름")
    next_level_remaining_points: int = Field(0, description="정책 2.0 레벨 경계 기준 다음 레벨까지 남은 점수")


class UserTokenListResponse(BaseModel):
    """사용자 토큰 상세 이력 응답"""

    items: List[TokenResponse] = Field(default_factory=list, description="토큰 발급 이력. 최신순")
    total_count: int = Field(0, description="필터 적용 후 전체 건수")
    limit: int = Field(50, description="조회 limit")
    offset: int = Field(0, description="조회 offset")
    summary: UserTokenSummary = Field(..., description="현재 사용자 토큰/레벨 요약")
