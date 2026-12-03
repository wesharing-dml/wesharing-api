from app.utils.enum_util import BaseEnum
from pydantic import BaseModel, Field
from typing import Optional
from datetime import datetime


class EndorsementType(BaseEnum):
    """보증 유형"""

    PEER = "PEER"  # Peer Endorsement (Active Member 이상)
    CIVIC = "CIVIC"  # Civic Endorsement (Community Pillar만 가능)
    TALENT = "TALENT"  # Talent Endorsement (재능 증명용 소셜 증명)


class EndorsementStatus(BaseEnum):
    """보증 상태"""

    PENDING = "PENDING"  # 보증 요청 대기 중
    APPROVED = "APPROVED"  # 보증 승인됨
    REJECTED = "REJECTED"  # 보증 거절됨
    COMPLETED = "COMPLETED"  # 보증 완료 (이벤트 종료 후 평가 완료)
    FAILED = "FAILED"  # 보증 실패 (문제 발생)


class EndorsementResponse(BaseModel):
    """보증 응답 (조회용)"""

    id: int
    endorser_id: int
    endorsee_id: int
    endorsement_type: EndorsementType
    booking_id: Optional[int] = None
    talent_id: Optional[int] = None
    status: EndorsementStatus
    endorsement_message: Optional[str] = None
    care_token_reward: float
    reward_issued: bool
    reward_issued_at: Optional[datetime] = None
    result_rating: Optional[float] = None
    result_notes: Optional[str] = None
    completed_at: Optional[datetime] = None
    endorsement_metadata: Optional[dict] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class EndorsementStatistics(BaseModel):
    """사용자 보증 통계 (간소화)"""

    user_id: int
    total_endorsements_given: int = Field(0, description="제공한 보증 수")
    total_endorsements_received: int = Field(0, description="받은 보증 수")
    total_tokens_earned: float = Field(0.0, description="보증으로 획득한 총 Care Token")
